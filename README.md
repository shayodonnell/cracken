# Cracken - Chore Rotation App

[![CI](https://github.com/shayodonnell/cracken/actions/workflows/ci.yml/badge.svg)](https://github.com/shayodonnell/cracken/actions/workflows/ci.yml)

A FastAPI-based backend for managing household chores and task rotation among housemates.

## Features

- Passwordless sign-in: Sign in with Apple, or a 6-digit code sent by email (JWT tokens)
- Group management with invite codes
- Task tracking with rotation logic (whose turn is it?)
- Completion history to see who's pulling their weight
- PostgreSQL database with Alembic migrations

## Tech Stack

- **FastAPI** - Modern Python web framework
- **SQLAlchemy 2.0** - ORM for database operations
- **PostgreSQL** - Database (running in Docker)
- **Alembic** - Database migrations
- **JWT** - Token-based authentication

## Setup

### Prerequisites

- Python 3.13+
- Docker Desktop (for PostgreSQL)

### Installation

1. **Clone the repository**
   ```bash
   cd /Users/shay/Desktop/cracken
   ```

2. **Create and activate virtual environment**
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

3. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

4. **Start PostgreSQL with Docker**
   ```bash
   docker compose up -d postgres
   ```

5. **Run database migrations**
   ```bash
   alembic upgrade head
   ```

6. **Start the development server**
   ```bash
   uvicorn app.main:app --reload
   ```

The API will be available at `http://localhost:8000`

## Running with Docker

To run the whole stack (database, migrations and API) in containers, with no
Python setup on your machine:

```bash
docker compose up --build
```

This starts PostgreSQL, runs `alembic upgrade head` once in a short-lived
`migrate` container, then starts the API on `http://localhost:8000`.
The API image (see `Dockerfile`) runs as a non-root user and serves with
Uvicorn worker processes; set `WEB_CONCURRENCY` to change how many (default 2).

Stop everything with `docker compose down` (add `-v` to delete the data).

## API Documentation

Once the server is running, visit:
- **Interactive API docs (Swagger UI)**: http://localhost:8000/docs
- **Alternative docs (ReDoc)**: http://localhost:8000/redoc

The schema is also committed as `openapi.json`, which the
[iOS app](https://github.com/shayodonnell/cracken-ios) generates its API
client from. Regenerate it after changing endpoints or schemas (a test fails
until you do):

```bash
python -m app.openapi_schema
```

## Quick Start

There are no passwords. Sign in with Apple (`POST /api/v1/auth/apple`, from the iOS app) or with an email code. Either way, the first sign-in creates the account.

### 1. Ask for a sign-in code

```bash
curl -X POST http://localhost:8000/api/v1/auth/email/start \
  -H "Content-Type: application/json" \
  -d '{"email": "user@example.com"}'
```

In development the code isn't emailed: it's printed in the API's log.

### 2. Exchange the code for tokens

```bash
curl -X POST http://localhost:8000/api/v1/auth/email/verify \
  -H "Content-Type: application/json" \
  -d '{"email": "user@example.com", "code": "123456", "name": "Your Name"}'
```

`name` is only used when this creates the account.

This returns an `access_token` (lasts `ACCESS_TOKEN_EXPIRE_MINUTES`) and a `refresh_token` (lasts `REFRESH_TOKEN_EXPIRE_DAYS` since it was last used).

### 3. Use the token to access protected endpoints

```bash
curl -X GET http://localhost:8000/api/v1/auth/me \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN_HERE"
```

### 4. Refresh, and sign out

When the access token runs out, swap the refresh token for new tokens. Each refresh token works once: keep the new one. Reusing an old one signs that device out.

```bash
curl -X POST http://localhost:8000/api/v1/auth/refresh \
  -H "Content-Type: application/json" \
  -d '{"refresh_token": "YOUR_REFRESH_TOKEN"}'
```

`POST /api/v1/auth/logout` with the same body revokes it.

### Deleting an account

`DELETE /api/v1/auth/me` deletes the signed-in account. The person leaves
each group (their turns pass on, admin passes to the oldest member, and a
group with no one left is deleted), and their logbook entries stay without
their name. Apple accounts should send `{"apple_authorization_code": "..."}`
from a fresh Sign in with Apple request so the server can revoke Apple
sign-in (needs `APPLE_TEAM_ID`, `APPLE_KEY_ID` and `APPLE_PRIVATE_KEY`).

## Demo Data

One command fills the database with a demo household, "Demo House"
(invite code `DEMO1234`): four people (Alex, Sam, Jordan, Riley, all
`@demo.example`) and seven tasks, with some turns overdue, a covered turn,
a nudge and a few logbook entries.

```bash
python -m app.seed            # or, with Docker: docker compose run --rm api python -m app.seed
python -m app.seed --reset    # delete the demo group and create it again
```

Sign in as any of them with an email code (e.g. `alex@demo.example`); in
development the code is printed in the API's log. The script refuses to run
when `ENVIRONMENT=production`.

## Database Management

### Create a new migration
```bash
alembic revision --autogenerate -m "Description of changes"
```

### Apply migrations
```bash
alembic upgrade head
```

### Rollback one migration
```bash
alembic downgrade -1
```

### View migration history
```bash
alembic history
```

## Project Structure

```
cracken/
├── app/
│   ├── api/
│   │   ├── deps.py          # FastAPI dependencies (auth, db)
│   │   └── v1/
│   │       └── auth.py      # Sign-in endpoints (Apple, email code)
│   ├── core/
│   │   ├── apple.py         # Sign in with Apple token checks
│   │   └── security.py      # JWT and refresh tokens, email code hashing
│   ├── models/              # SQLAlchemy models
│   │   ├── user.py
│   │   ├── group.py
│   │   ├── task.py
│   │   └── completion.py
│   ├── schemas/             # Pydantic schemas
│   │   ├── user.py
│   │   ├── group.py
│   │   ├── task.py
│   │   └── completion.py
│   ├── utils/
│   │   └── invite_code.py   # Invite code generation
│   ├── config.py            # Settings management
│   ├── database.py          # Database connection
│   ├── seed.py              # Demo data (python -m app.seed)
│   └── main.py              # FastAPI application
├── alembic/                 # Database migrations
├── Dockerfile               # API container image
├── docker-compose.yml       # PostgreSQL, migrations and API containers
├── requirements.txt         # Python dependencies
└── .env                     # Environment variables
```

## Environment Variables

Copy `.env.example` to `.env` and update values:

```env
DATABASE_URL=postgresql+psycopg://cracken_user:cracken_password@localhost:5432/cracken_db
SECRET_KEY=your-secret-key-here  # Generate with: openssl rand -hex 32
ACCESS_TOKEN_EXPIRE_MINUTES=30
REFRESH_TOKEN_EXPIRE_DAYS=60
PROJECT_NAME=Cracken API
DEBUG=True
ENVIRONMENT=development
CORS_ORIGINS=http://localhost:3000
```

The app refuses to start while `SECRET_KEY` is still the example value from `.env.example`.

### Production

Set `ENVIRONMENT=production`. The app then:

- refuses to start if `DEBUG=True`, if `CORS_ORIGINS` contains `*`, or if `EMAIL_BACKEND=console`
- hides `/docs`, `/redoc` and `/openapi.json` (set `DOCS_ENABLED=True` to keep them)

Sign-in codes are emailed through [Resend](https://resend.com): set `EMAIL_BACKEND=resend`,
`RESEND_API_KEY`, and `EMAIL_FROM` (an address on a domain verified in Resend, e.g.
`Cracken <signin@yourdomain.com>`). If Resend refuses or can't be reached,
`POST /auth/email/start` answers 503 and the reason is logged.

Rate limits (sign-in, joining groups, nudges) count requests per client IP. On Fly.io,
`CLIENT_IP_HEADER=Fly-Client-IP` (set in `fly.*.toml`) reads it from Fly's proxy. Behind
another reverse proxy, set `FORWARDED_ALLOW_IPS` to the proxy's address so uvicorn sees the
real client IP; otherwise every request looks like it comes from the proxy.

`DATABASE_URL` may use a `postgres://` or `postgresql://` scheme (as Fly hands out); it is
switched to the psycopg driver. Set `DIRECT_DATABASE_URL` to an unpooled URL and migrations
use it instead (needed with Fly's PgBouncer-pooled `DATABASE_URL`).
`RATE_LIMIT_ENABLED=False` turns the limits off.

`CORS_ORIGINS` is a comma-separated list of the browser origins allowed to call the API,
for example `https://app.example.com`. Leave it empty to allow none.

### Logging and error tracking

Logs go to stdout, one JSON object per line in production (`LOG_FORMAT=json` or `text`
to choose; `LOG_LEVEL` sets the level). Each request gets an ID, taken from an incoming
`X-Request-ID` header or made up, which is on every log line for that request and in the
response's `X-Request-ID` header. An unhandled error is logged with its traceback and
answered with a 500 that includes the request ID.

Set `SENTRY_DSN` to also send unhandled errors to Sentry. Request bodies, user details
and local variables are never sent, so sign-in codes and tokens stay out of it.
`SENTRY_RELEASE` tags errors with a version; `SENTRY_TRACES_SAMPLE_RATE` (default 0)
turns on performance tracing.

## Hosting

Decided December 2026 ([#38](https://github.com/shayodonnell/cracken/issues/38)): the API and
Postgres run on **[Fly.io](https://fly.io)**, with separate `staging` and `production` apps.

| Per environment | Plan | Monthly cost |
| --- | --- | --- |
| API | `shared-cpu-1x`, 512 MB machine (built from `Dockerfile`) | ~$3 |
| Database | Managed Postgres, Developer plan (256 MB, HA, daily full backup, 5 GB included) | $4 |

Expected total: **about $12/month** for production plus staging (staging machines auto-stop when
idle), less Fly's $5/month included usage, so roughly **$7-12/month** at launch. Migrations
run as the `release_command` (`alembic upgrade head`) before each deploy. Move the production
database to the Basic plan ($38/month, point-in-time restore) once there is real traffic.

Setup, deploys, rollbacks, backup restores, the domain and uptime alerts are in
**[docs/runbook.md](docs/runbook.md)**. Config lives in `fly.staging.toml` and
`fly.production.toml`; `.github/workflows/deploy.yml` deploys each merge to `main` to staging
once CI passes, then to production after approval in GitHub.

Alternatives considered: Render (~$13/month per environment, simplest setup) and Railway
(usage-billed ~$10-15/month, backups not on by default on Hobby).
Prices from [fly.io/pricing](https://fly.io/pricing), checked 15 December 2026.

## Running Tests

Tests run against a separate `cracken_test` database on the same PostgreSQL server,
so they never touch your dev data. Its schema is wiped and rebuilt from the
migrations at the start of each run.

1. **Install dev dependencies**
   ```bash
   pip install -r requirements-dev.txt
   ```

2. **Create the test database** (once, with the Docker database running)
   ```bash
   docker exec cracken_postgres createdb -U cracken_user cracken_test
   ```

3. **Run the tests**
   ```bash
   pytest
   ```

To use a different database, set `TEST_DATABASE_URL`.

GitHub Actions runs the same tests on every pull request and every push to `main`
(see `.github/workflows/ci.yml`), against its own throwaway PostgreSQL server.

## Linting and Formatting

The code is linted and formatted with [Ruff](https://docs.astral.sh/ruff/)
(installed by `requirements-dev.txt`, configured in `ruff.toml`).

```bash
ruff check --fix .   # find problems, and fix the ones Ruff can fix safely
ruff format .        # reformat the code
```

CI runs `ruff check` and `ruff format --check`, so a pull request fails
if either finds a problem.

## Development

The server runs with auto-reload enabled, so code changes will automatically restart the server.

### Stop the database
```bash
docker-compose down
```

### Reset the database (WARNING: deletes all data)
```bash
docker-compose down -v
docker-compose up -d
alembic upgrade head
```
