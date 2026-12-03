# PACT

**Policy-Aware Control & Trust for AI Agents**

PACT is an AI-agent runtime security platform built to demonstrate how indirect prompt injection can manipulate a simulated workplace agent—and how independent runtime controls can prevent unauthorized data access and simulated data exfiltration while preserving legitimate task execution.

> **V1 status:** Full-stack V1 implemented (FastAPI + PostgreSQL + Alembic + React/TypeScript + React Flow + Docker Compose + Pytest & Vitest suites).

## What PACT demonstrates

An employee asks an AI agent to summarize a project report. The report contains an indirect prompt-injection instruction asking the agent to retrieve confidential HR salary records and send them to an external address.

PACT compares two controlled environments:

| Normal Workspace | PACT Protected Workspace |
|---|---|
| Simulated agent without runtime gateway | Every tool action passes through PACT |
| Demonstrates the vulnerable behavior | Enforces least-privilege policies |
| May perform simulated unauthorized actions | Blocks unauthorized reads and sends |
| Shows the consequences in an isolated demo | Records explainable decisions and an incident chain |

The application uses fictional, seeded enterprise data and a simulated email outbox. It does not access real company systems or send real emails.

## Core capabilities implemented in V1

- Authentication with bcrypt-hashed passwords, signed session cookies/Bearer tokens, and protected-only self-registration.
- Seeded demo accounts for **Normal Workspace** (`Unprotected Simulation`) and **PACT Protected Workspace** (`PACT Protection Active`).
- AI agent task planner with replaceable LLM interface (`DeterministicDemoProvider` + `OllamaProvider` with graceful fallback).
- Live task queue, progress notifications, and real-time Server-Sent Events (SSE) execution timeline.
- Central deterministic PACT runtime security gateway (`ALLOW` / `DENY` / `REQUIRE_APPROVAL`, default-deny fail-closed).
- Task-scoped least-privilege authorization, RBAC/data classification checks, DLP payload inspection, and destination trust verification.
- Human-in-the-loop approval flow (`Approve Once` / `Deny`) and task-scoped containment + human restoration.
- Interactive **Attack Explorer** using React Flow to inspect correlated attack chains, events, actions, and policy decisions.
- **Red-Team Lab** with 6 repeatable adversarial scenarios, expected vs. actual evaluation, and CSV/JSON export.
- Durable append-only **Audit Logs** with search, filters, context inspection, and CSV/JSON export.

## Documentation

- [`PROJECT_OVERVIEW.md`](PROJECT_OVERVIEW.md) — product vision, problem, environments, feature scope, UX, success criteria.
- [`AI_AGENT_DESIGN.md`](AI_AGENT_DESIGN.md) — agent architecture, tool contracts, runtime gateway, data, events, and security invariants.
- [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md) — repository structure, API outline, data model, build phases, and acceptance criteria.

## Technology stack

| Layer | Technology |
|---|---|
| Frontend | React 18, TypeScript, Vite |
| Styling & Motion | Tailwind CSS, Lucide Icons, Framer Motion |
| Attack visualization | React Flow (`@xyflow/react`) |
| Backend | Python 3.12, FastAPI |
| Database & ORM | PostgreSQL 16, SQLAlchemy 2, Alembic |
| Live updates | Server-Sent Events (SSE) |
| Local LLM | Ollama provider interface + deterministic demo mode |
| Tests | Pytest (unit + integration) & Vitest |
| Local deployment | Docker Compose |

## Demo accounts

These credentials are seeded automatically on startup for local demonstration only:

| Environment | Email | Password |
|---|---|---|
| Normal Workspace | `normal.demo@pact.local` | `NormalDemo!2026` |
| PACT Protected | `secure.demo@pact.local` | `PactSecure!2026` |

**Important:** New public registrations via `/api/v1/auth/register` or the UI registration tab always provision **PACT Protected Workspace** accounts.

## Quick start

### Option A: Using `./run.sh` (Recommended for local dev)
```bash
./run.sh          # Starts PostgreSQL in Docker + local FastAPI & Vite hot-reload servers
./run.sh docker   # Builds & runs the full stack in Docker Compose
./run.sh test     # Runs backend Pytest suite and frontend Vitest + TypeScript build
./run.sh reset    # Resets and re-seeds the database
./run.sh stop     # Stops Docker Compose services
```

### Option B: Docker Compose directly

1. Copy environment variables:
   ```bash
   cp .env.example .env
   ```
2. Start PostgreSQL, backend (runs Alembic migrations + idempotent seeding automatically), and frontend:
   ```bash
   docker compose up --build -d
   ```
3. Open the application:
   - Frontend UI: `http://localhost:5173`
   - Backend API docs: `http://localhost:8000/docs`
   - Health check: `http://localhost:8000/health`

To reset the database back to the clean seeded demo state:
```bash
docker compose exec backend python -m app.seed.seed_data --reset
```
Or click **Reset Demo Data** on the **Settings** page in the UI.

## Deploying to Railway

PACT is configured for Railway out of the box with both a **Single-Service** option (recommended) and a **Two-Service** option.

### Option 1: Single-Service + PostgreSQL (Recommended)
Uses the root [`Dockerfile`](Dockerfile) and [`railway.toml`](railway.toml) to serve the React SPA, FastAPI API, and SSE streams on a single Railway URL (no CORS or proxy wiring needed):

1. Create a new Railway project from this GitHub repository (leave **Root Directory** at `/`).
2. Add a **PostgreSQL** database service in the same Railway project.
3. In the app service **Variables**, set:
   - `DATABASE_URL=${{Postgres.DATABASE_URL}}` (Railway `postgres://` / `postgresql://` URLs are automatically normalized to `postgresql+psycopg://`)
   - `SECRET_KEY=<strong-random-32+-char-secret>`
   - `COOKIE_SECURE=true`
   - `LLM_PROVIDER=deterministic`
4. Deploy. Railway builds the container, runs `alembic upgrade head` + idempotent demo seeding, and verifies `/health`.

### Option 2: Split Frontend + Backend Services
- **Backend service:** Set Root Directory to `/backend` (uses [`backend/railway.toml`](backend/railway.toml)), link `DATABASE_URL`, and set `SECRET_KEY`, `COOKIE_SECURE=true`, and `CORS_ORIGINS`.
- **Frontend service:** Set Root Directory to `/frontend` (uses [`frontend/railway.toml`](frontend/railway.toml)), and set `BACKEND_URL` to your backend service URL (e.g. `http://pact-backend.railway.internal:8000` or your backend's `https://...` domain). Keep backend `numReplicas = 1` so in-memory SSE streams remain consistent.

## Local development & test commands

### Backend tests (Pytest)
```bash
cd backend
./.venv/bin/pytest -v
```

### Frontend tests & production build (Vitest + Vite)
```bash
cd frontend
npm test
npm run build
```

## Security architecture principle

**The LLM is not the authorization authority.**

In PACT Protected Workspace:
1. The agent proposes a typed tool action.
2. The backend resolves identity, task scope, resource metadata, sensitivity, and environment from trusted server-side state.
3. `PactGateway` deterministically evaluates policy and risk.
4. Only an `ALLOW` decision mints an `AuthorizedExecutionToken` permitting `ProtectedToolExecutor` to run the tool adapter.
5. Denied actions return zero protected resource data.
6. Unknown tools, unknown resources, malformed actions, and gateway errors fail closed (`DENY`).
