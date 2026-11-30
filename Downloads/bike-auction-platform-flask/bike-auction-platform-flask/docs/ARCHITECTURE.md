# RevBid architecture and design

## System components

- **React web client (`web/`)**: Original React 19/TypeScript SPA, copied unchanged from the supplied repository. It presents auction lists, detail/bid workflows, authentication, and admin pages.
- **Flask API (`server/`)**: Python Flask application exposing the original REST endpoints. `server/run.py` owns the HTTP/Socket.IO listener and starts the lifecycle scheduler.
- **MySQL**: Relational source of truth for users, bikes, auctions, and bids. The original four-table schema and constraints are retained.
- **Socket.IO**: Process-local realtime channel for lobby and per-auction updates, implemented with Flask-SocketIO.
- **Development deployment**: Docker Compose runs MySQL and Flask. The original Vite frontend runs separately on port 8443 and calls the API on port 4000.

## Database model

The schema is defined in `server/migrate.py` and preserves the original MySQL tables:

- `users`: unique email, bcrypt password hash, name, and `user`/`admin` role.
- `bikes`: make/model/year, mileage, condition notes, and optional image URL.
- `auctions`: bike foreign key, starting/current price, minimum increment, optional highest bidder, status, UTC start/end `DATETIME`, and version.
- `bids`: auction/user foreign keys, amount, request UUID, optional serialized result snapshot, timestamp, and a unique `(user_id, request_id)` key for idempotent retries.

Auction status values are `scheduled`, `live`, `ended`, and `cancelled`. The API maps the user-facing `upcoming` filter to stored status `scheduled`. Lifecycle comparisons and API server time use MySQL `UTC_TIMESTAMP()`.

## API surface

| Method/path | Access | Purpose |
|---|---|---|
| `POST /api/auth/register` | Public, rate-limited | Register a user and return JWT |
| `POST /api/auth/login` | Public, rate-limited | Verify credentials and return JWT |
| `GET /api/auth/me` | Bearer token | Current account |
| `GET /api/auctions?status=...&sort=...` | Public | List and count auctions |
| `GET /api/auctions/:id` | Public | Auction details and masked recent bidders |
| `POST /api/auctions/:id/bids` | Signed-in user | Place/retry a bid |
| `GET/POST /api/bikes` | Admin | List/create bike inventory |
| `POST /api/auctions` | Admin | Schedule an auction |
| `PATCH /api/auctions/:id/cancel` | Admin | Cancel scheduled/live auction |
| `GET /api/admin/stats`, `/api/admin/auctions` | Admin | Dashboard data |
| `GET /health`, `GET /metrics` | Public or optional metrics token | Health and Prometheus metrics |

The Flask backend keeps the original JSON field names and error envelope. SQL values are parameterized; sort clauses are selected from a fixed whitelist.

## Auction lifecycle

The scheduler starts from `run.py` and ticks every two seconds. It promotes a scheduled auction to live when `starts_at <= UTC_TIMESTAMP()` and `ends_at > UTC_TIMESTAMP()`. Auctions with elapsed end times transition from scheduled/live to ended. Cancellation uses a guarded update, preventing a cancelled auction from being transitioned by the scheduler.

The scheduler is process-local, matching the original single-API-instance assumption. Multiple instances can independently run ticks and emit duplicate transition events; stored status predicates keep transitions idempotent but do not coordinate notifications across instances.

## Bid processing and realtime

`server/app/__init__.py` opens a MySQL transaction, locks the auction row with `SELECT ... FOR UPDATE`, checks its status and UTC time window, rejects self-overbids, and computes money thresholds in integer cents. The first bid may equal the starting price; later bids must meet current price plus the minimum increment. Accepted bids update price/high bidder/status and may extend the end by 30 seconds when within the anti-sniping window. A unique user/request UUID prevents duplicate writes; the original response snapshot is returned for retries. Transactions commit on success and roll back on exceptions.

After commit, the API emits `bid:placed` to an auction room and `auction:updated` to the lobby. Status transitions emit `auction:status`. Realtime publishing is best effort; REST/database state remains authoritative. Socket.IO rooms and the scheduler are process-local, matching the original deployment assumptions.

## Authentication and security

- Passwords are hashed with bcrypt; registration/login responses expose only public user fields.
- JWT bearer tokens carry the subject and role and expire according to `JWT_EXPIRES_IN`.
- Admin routes require authentication and the `admin` role.
- Request bodies are validated before database writes; rate limits protect authentication and bidding.
- CORS allows the configured production Vercel origin and local Vite origins. Arbitrary origins are not allowed.
- Database errors are logged server-side and return sanitized service errors.

## Observability

Request IDs are returned in `X-Request-Id`. Prometheus metrics track HTTP latency/status, bid outcomes, WebSocket connections, scheduler ticks, and auction transitions. `METRICS_TOKEN` can protect `/metrics`; when unset, the endpoint is public and should be restricted at the deployment/network layer if that is not appropriate.
