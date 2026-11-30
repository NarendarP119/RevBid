# RevBid — Motorcycle Auction Platform

This is the original RevBid motorcycle auction project with its **original React frontend preserved** and its Node.js/Express backend ported to Python/Flask.

## What remains unchanged

- `web/` is copied byte-for-byte from the supplied original repository. React components, TypeScript, styling, images, routes, layout, and UI behavior have not been redesigned.
- The original four-table MySQL schema is retained: `users`, `bikes`, `auctions`, and `bids`.
- REST paths, JSON request/response shapes, JWT bearer authentication, user/admin roles, Socket.IO event names/rooms, auction states, bid transaction rules, request idempotency, and 30-second anti-sniping behavior are ported from the original backend.

## Technology

- Frontend: React 19, TypeScript, Vite, Tailwind CSS v4, React Router (unchanged)
- Backend: Python 3.12, Flask, Flask-SocketIO
- Database: MySQL 8.4 with the original schema
- Persistence: SQLAlchemy connection pool with parameterized SQL / PyMySQL
- Authentication: JWT + bcrypt
- Realtime: Socket.IO protocol via Flask-SocketIO
- Observability: Prometheus metrics and request logging

## Run with Docker (Windows PowerShell)

Docker Desktop must be running. No local Python, Conda, virtual environment, or local MySQL installation is required for the backend.

1. From the repository root, build and start MySQL + Flask:

   ```powershell
   docker compose up -d --build
   ```

   The MySQL container listens on host port `3307` (container port `3306`) to avoid colliding with another local MySQL container. Flask listens on `http://localhost:4000`.

2. Create the original database tables:

   ```powershell
   docker compose exec backend python migrate.py
   ```

3. Optional: seed the demo bidder and an admin. Set an admin password first:

   ```powershell
   $env:ADMIN_SEED_PASSWORD = 'Choose-A-Strong-Local-Admin-Password'
   docker compose exec -e ADMIN_SEED_PASSWORD=$env:ADMIN_SEED_PASSWORD backend python seed.py
   Remove-Item Env:ADMIN_SEED_PASSWORD
   ```

   Demo bidder (created only after seeding): `demo@revbid.com` / `Demo@12345`.
   Admin email: `admin@revbid.com`; its password is the value you supplied to `ADMIN_SEED_PASSWORD`.

4. Optional: seed the original sample bikes and auctions. This script inserts sample data only when there are no auctions:

   ```powershell
   docker compose exec backend python seed_auctions.py
   ```

5. Check the API:

   - Health: `http://localhost:4000/health` (expected `{"status":"ok","db":"up"}`)
   - API root: `http://localhost:4000/`

6. Run the **unchanged original frontend** in another terminal:

   ```powershell
   Set-Location web
   npm install
   npm run dev
   ```

   Open `http://localhost:8443`. The original frontend already points to `http://localhost:4000` during Vite development, so no frontend code or environment change is needed.

## API compatibility

| Method | Path | Access |
|---|---|---|
| POST | `/api/auth/register` | Public |
| POST | `/api/auth/login` | Public |
| GET | `/api/auth/me` | Bearer token |
| GET | `/api/auctions?status=live\|upcoming\|ended&sort=ending_soon\|price_asc\|price_desc` | Public |
| GET | `/api/auctions/:id` | Public |
| POST | `/api/auctions/:id/bids` | Signed-in user |
| GET / POST | `/api/bikes` | Admin |
| POST | `/api/auctions` | Admin |
| PATCH | `/api/auctions/:id/cancel` | Admin |
| GET | `/api/admin/stats` | Admin |
| GET | `/api/admin/auctions` | Admin |
| GET | `/health` | Public |
| GET | `/metrics` | Public or `METRICS_TOKEN` protected |

Socket.IO compatibility: clients can emit `lobby:join`, `auction:join` with `{auctionId}`, and `auction:leave`. The backend publishes `bid:placed`, `auction:updated`, and `auction:status` with the original payload structure.

## Backend environment

Docker Compose supplies local development settings. For non-Docker deployment, copy `server/.env.example` to `server/.env` and set `JWT_SECRET`, `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`, and `DB_SSL` for your environment. Never use the local development secret or passwords in production.

## Notes

- `server/` contains the Flask backend; the old Node.js runtime files and npm scripts are removed from the active backend.
- The original MySQL table definitions are reproduced in `server/migrate.py`. The migration uses `CREATE TABLE IF NOT EXISTS` and adds `bids.response_json` to an older compatible `bids` table if needed.
- The scheduler is process-local and runs every two seconds, matching the original single-instance deployment assumption.
- Do not run destructive database reset commands against a database containing data you want to keep.
