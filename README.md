




RevBid — Motorcycle Auction Platform
RevBid is a full-stack web application for listing motorcycles and running online auctions. Customers can browse auctions, view motorcycle and auction details, register or sign in, and place bids. Administrators can manage motorcycle listings and auctions.

The project uses a React and TypeScript frontend with a Python Flask backend. The backend communicates with a MySQL-compatible database and uses Socket.IO for real-time auction updates.

Live Application
Frontend: https://revbid-frontend.onrender.com/
Backend API: https://revbid-api-3cc2.onrender.com/
Database: TiDB Cloud (MySQL compatible)
The frontend and backend are deployed separately. The backend URL is an API service, not the customer-facing website.

Features
Customer features
Register and sign in.
Browse motorcycle auctions.
View auction details and current bidding information.
Place bids on eligible auctions.
Receive live auction and bid updates through Socket.IO.
Administrator features
Access protected administrator functionality.
Create motorcycle listings.
Create and manage auctions.
Cancel auctions.
View administrator statistics and auction information.
Auction and backend behavior
JWT-based authentication and role-based authorization.
Password hashing with bcrypt.
Server-side bid validation.
Database transactions and row locking for concurrent bid processing.
Idempotency support for bid requests.
Anti-sniping behavior: a qualifying bid close to the auction's end can extend the end time by 30 seconds.
Background scheduler for auction state transitions.
Prometheus metrics and request logging.
Technology Stack
Layer	Technologies
Frontend	React 19, TypeScript, React Router, Vite
Styling	Tailwind CSS v4 and project CSS
Backend	Python 3.12, Flask, Flask-SocketIO
Database	MySQL 8.4 locally; TiDB Cloud in the deployed setup
Database access	SQLAlchemy, PyMySQL
Authentication	JWT, bcrypt
Real-time communication	Socket.IO client and Flask-SocketIO
Containerization	Docker, Docker Compose
Deployment	Render
Testing	Pytest, Vitest, React Testing Library
Architecture
Browser
  |
  | React UI / TypeScript
  v
Frontend (Vite build, hosted on Render Static Site)
  |
  | HTTP REST API + Socket.IO
  v
Backend (Python Flask, hosted on Render Web Service)
  |
  | SQLAlchemy / PyMySQL
  v
MySQL-compatible database (TiDB Cloud)
The frontend handles presentation, navigation, and user interactions. The Flask backend enforces authentication, authorization, validation, and auction rules. Persistent application data is stored in the database. Socket.IO is used to distribute real-time auction events to connected clients.

Repository Structure
RevBid/
├── docs/
│   └── ARCHITECTURE.md
├── server/
│   ├── app/
│   │   └── __init__.py       # Flask app, API routes, auction logic, Socket.IO
│   ├── tests/
│   │   └── test_api_contract.py
│   ├── migrate.py            # Database schema creation / migration
│   ├── seed.py               # Optional demo user and admin seeding
│   ├── seed_auctions.py      # Optional sample auction data
│   ├── run.py                # Backend entry point
│   ├── requirements.txt
│   └── Dockerfile
├── web/
│   ├── src/
│   │   ├── pages/            # Customer and administrator pages
│   │   ├── App.tsx           # Application routes
│   │   ├── api.ts            # HTTP API client
│   │   ├── auth.tsx          # Authentication state and helpers
│   │   ├── socket.ts         # Socket.IO client setup
│   │   └── main.tsx          # React entry point
│   ├── package.json
│   └── index.html
├── docker-compose.yml
└── README.md
Database Overview
The application uses four main relational tables:

Table	Purpose
users	Customer and administrator accounts, password hashes, and roles
bikes	Motorcycle listing information
auctions	Auction configuration, prices, status, and start/end times
bids	Bid records, bidder references, amounts, and request information
The migration definitions are maintained in server/migrate.py. Review that file for the exact columns, constraints, indexes, and relationships used by the current version.

API Overview
Method	Endpoint	Access	Purpose
POST	/api/auth/register	Public	Register an account
POST	/api/auth/login	Public	Sign in and obtain an authentication token
GET	/api/auth/me	Authenticated	Get the current user's information
GET	/api/auctions	Public	List auctions; supports status and sorting filters
GET	/api/auctions/<id>	Public	Get auction details
POST	/api/auctions/<id>/bids	Authenticated user	Submit a bid
GET	/api/bikes	Admin	List motorcycle records
POST	/api/bikes	Admin	Create a motorcycle listing
POST	/api/auctions	Admin	Create an auction
PATCH	/api/auctions/<id>/cancel	Admin	Cancel an auction
GET	/api/admin/stats	Admin	Get administrator statistics
GET	/api/admin/auctions	Admin	List auctions for administration
GET	/health	Public	Check service and database health
GET	/metrics	Configurable	Prometheus metrics endpoint
Socket.IO events
Client events:

lobby:join
auction:join with { "auctionId": "..." }
auction:leave
Server events:

bid:placed
auction:updated
auction:status
Run Locally with Docker
Prerequisites
Git
Docker Desktop with Docker Compose
Node.js and npm (for running the frontend outside Docker)
1. Clone the repository
git clone https://github.com/NarendarP119/RevBid.git
cd RevBid/Downloads/bike-auction-platform-flask/bike-auction-platform-flask
The nested path above reflects the current repository layout. If the project folders are moved to the repository root later, run the commands from that new project root instead.

2. Start the database and backend
Start Docker Desktop, then run from the directory containing docker-compose.yml:

docker compose up -d --build
The supplied Compose configuration maps the local MySQL container to host port 3307 and the Flask backend to http://localhost:4000.

3. Create the database tables
docker compose exec backend python migrate.py
4. Optional: create demo and administrator accounts
Set a strong local administrator password before running the seed script.

Windows PowerShell:

$env:ADMIN_SEED_PASSWORD = 'Choose-A-Strong-Local-Admin-Password'
docker compose exec -e ADMIN_SEED_PASSWORD=$env:ADMIN_SEED_PASSWORD backend python seed.py
Remove-Item Env:ADMIN_SEED_PASSWORD
macOS / Linux:

export ADMIN_SEED_PASSWORD='Choose-A-Strong-Local-Admin-Password'
docker compose exec -e ADMIN_SEED_PASSWORD="$ADMIN_SEED_PASSWORD" backend python seed.py
unset ADMIN_SEED_PASSWORD
After successful seeding:

Demo customer: demo@revbid.com / Demo@12345
Administrator: admin@revbid.com / the password supplied through ADMIN_SEED_PASSWORD
These are local seed-account details, not guaranteed production credentials. Do not commit passwords or secrets to Git.

5. Optional: add sample auctions
docker compose exec backend python seed_auctions.py
The seed script is intended to insert sample data when there are no auctions. Review the script before running it against any database containing data you need to preserve.

6. Check the backend
Health endpoint: http://localhost:4000/health
API root: http://localhost:4000/
The health endpoint should report that the service is running and the database is reachable.

7. Start the frontend
Open another terminal:

cd web
npm install
npm run dev
Open the local Vite URL shown in the terminal. The project README's development configuration uses http://localhost:8443 for the frontend and http://localhost:4000 for the backend.

Environment Configuration
For a non-Docker backend deployment, use server/.env.example as a reference and configure the required environment variables in the hosting provider's environment settings.

Typical settings include:

JWT_SECRET — a strong, private signing secret.
DB_HOST, DB_PORT, DB_NAME — database connection details.
DB_USER, DB_PASSWORD — database credentials.
DB_SSL and any required CA certificate configuration — secure database connection settings.
CLIENT_ORIGINS — allowed frontend origin(s) for CORS.
ADMIN_SEED_PASSWORD — only when intentionally running the account seed script.
Never commit .env files, database passwords, JWT secrets, private certificates, or production credentials. Use the hosting provider's secret environment-variable facility.

Testing
Backend tests
From the server/ directory in an environment with the dependencies installed:

pytest
Frontend tests
From the web/ directory:

npm test
Frontend production build
npm run build
Deployment Notes
The current deployment uses separate Render services:

Static Site: React frontend at https://revbid-frontend.onrender.com/
Web Service: Flask backend at https://revbid-api-3cc2.onrender.com
Database: TiDB Cloud
Configure the frontend API base URL to point to the deployed backend. Configure backend CORS to allow the deployed frontend origin. Configure the database connection and TLS settings in the backend service's environment variables.

For React single-page application routes (for example /auctions and /login), configure a Render rewrite from /* to /index.html so direct navigation and browser refreshes are handled by the React application. This is a rewrite, not a redirect.

Free hosting instances may sleep when idle, so the first request after inactivity can take longer.

Security and Operational Notes
Passwords are stored as bcrypt hashes; never store plaintext passwords.
Keep JWT secrets and database credentials private.
Enforce authorization and bid validation on the backend; frontend checks alone are not security controls.
Do not run migrations, seed scripts, or reset operations against production without understanding their effects and having a backup where appropriate.
The auction scheduler is process-local; the current architecture assumes a single backend instance for scheduler execution. Review this before scaling to multiple backend instances.
Project Background
RevBid is a full-stack motorcycle auction platform built using React, TypeScript, Python Flask, and MySQL-compatible TiDB. It enables users to browse motorcycle auctions, place real-time bids, and track auction activity. Administrators can manage motorcycle listings and auctions through a dedicated dashboard. The platform implements secure authentication, role-based access control, concurrent bid processing, and real-time auction updates using Socket.IO.






