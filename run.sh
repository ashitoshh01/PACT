#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
VENV_DIR="$BACKEND_DIR/.venv"

MODE="${1:-local}"

# Ensure .env exists
if [ ! -f "$ROOT_DIR/.env" ] && [ -f "$ROOT_DIR/.env.example" ]; then
  cp "$ROOT_DIR/.env.example" "$ROOT_DIR/.env"
  echo "[PACT] Created .env from .env.example"
fi

# Load .env defaults for ports/credentials if present
if [ -f "$ROOT_DIR/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT_DIR/.env"
  set +a
fi

DB_USER="${POSTGRES_USER:-pact}"
DB_PASS="${POSTGRES_PASSWORD:-pact_dev_password}"
DB_NAME="${POSTGRES_DB:-pact}"
DB_PORT="${POSTGRES_HOST_PORT:-5436}"

export DATABASE_URL="postgresql+psycopg://${DB_USER}:${DB_PASS}@127.0.0.1:${DB_PORT}/${DB_NAME}"
export OLLAMA_BASE_URL="http://127.0.0.1:11434"

ensure_backend_venv() {
  if [ ! -x "$VENV_DIR/bin/python" ]; then
    echo "[PACT] Creating Python virtual environment in backend/.venv..."
    python3 -m venv "$VENV_DIR"
    "$VENV_DIR/bin/pip" install --upgrade pip -q
    "$VENV_DIR/bin/pip" install -r "$BACKEND_DIR/requirements.txt" -q
  fi
}

ensure_frontend_deps() {
  if [ ! -d "$FRONTEND_DIR/node_modules" ]; then
    echo "[PACT] Installing frontend npm dependencies..."
    (cd "$FRONTEND_DIR" && npm install --no-audit --no-fund)
  fi
}

ensure_postgres_running() {
  echo "[PACT] Ensuring PostgreSQL container (port ${DB_PORT}) is running..."
  (cd "$ROOT_DIR" && docker compose up -d db)

  echo "[PACT] Waiting for PostgreSQL to accept connections..."
  for _ in $(seq 1 30); do
    if (cd "$ROOT_DIR" && docker compose exec -T db pg_isready -U "$DB_USER" -d "$DB_NAME" >/dev/null 2>&1); then
      return 0
    fi
    sleep 1
  done
  echo "[PACT] ERROR: PostgreSQL did not become ready in time." >&2
  exit 1
}

run_migrations_and_seed() {
  echo "[PACT] Applying Alembic migrations..."
  (cd "$BACKEND_DIR" && "$VENV_DIR/bin/alembic" upgrade head)
  echo "[PACT] Seeding demo workspace (idempotent)..."
  (cd "$BACKEND_DIR" && "$VENV_DIR/bin/python" -m app.seed.seed_data)
}

usage() {
  cat <<EOF
Usage: ./run.sh [command]

Commands:
  local   (default) Start PostgreSQL in Docker + FastAPI & Vite locally with hot reload
  docker  Build and start all services in Docker Compose (db, backend, frontend)
  reset   Reset and re-seed the local database
  test    Run backend pytest suite and frontend Vitest + TypeScript build
  stop    Stop Docker Compose services
  help    Show this help message
EOF
}

case "$MODE" in
  local)
    ensure_backend_venv
    ensure_frontend_deps
    # Free ports 8000/5173 if Docker backend/frontend containers are currently running
    (cd "$ROOT_DIR" && docker compose stop backend frontend >/dev/null 2>&1 || true)
    ensure_postgres_running
    run_migrations_and_seed

    BACKEND_PID=""
    FRONTEND_PID=""
    cleanup() {
      echo ""
      echo "[PACT] Shutting down local servers..."
      for pid in "$FRONTEND_PID" "$BACKEND_PID"; do
        if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
          pkill -TERM -P "$pid" 2>/dev/null || true
          kill -TERM "$pid" 2>/dev/null || true
        fi
      done
      for pid in "$FRONTEND_PID" "$BACKEND_PID"; do
        if [ -n "$pid" ]; then
          wait "$pid" 2>/dev/null || true
        fi
      done
    }
    trap cleanup INT TERM EXIT

    echo "[PACT] Starting FastAPI backend on http://localhost:8000 ..."
    (cd "$BACKEND_DIR" && exec "$VENV_DIR/bin/uvicorn" app.main:app --host 0.0.0.0 --port 8000 --reload --timeout-graceful-shutdown 1) &
    BACKEND_PID=$!

    echo "[PACT] Starting Vite frontend on http://localhost:5173 ..."
    (cd "$FRONTEND_DIR" && exec "$FRONTEND_DIR/node_modules/.bin/vite" --host 0.0.0.0 --port 5173) &
    FRONTEND_PID=$!

    echo ""
    echo "============================================================"
    echo "  PACT Local Dev Environment Running"
    echo "  Frontend UI : http://localhost:5173"
    echo "  Backend API : http://localhost:8000/docs"
    echo "  Protected   : secure.demo@pact.local / PactSecure!2026"
    echo "  Normal Demo : normal.demo@pact.local / NormalDemo!2026"
    echo "  Press Ctrl+C to stop both servers."
    echo "============================================================"
    echo ""

    wait "$BACKEND_PID" "$FRONTEND_PID"
    ;;

  docker)
    echo "[PACT] Building and starting Docker Compose stack..."
    (cd "$ROOT_DIR" && docker compose up --build -d && docker compose ps)
    echo "[PACT] Frontend: http://localhost:5173 | API Docs: http://localhost:8000/docs"
    ;;

  reset)
    ensure_backend_venv
    ensure_postgres_running
    echo "[PACT] Resetting and re-seeding database..."
    (cd "$BACKEND_DIR" && "$VENV_DIR/bin/alembic" upgrade head && "$VENV_DIR/bin/python" -m app.seed.seed_data --reset)
    ;;

  test)
    ensure_backend_venv
    ensure_frontend_deps
    echo "[PACT] Running backend Pytest suite..."
    (cd "$BACKEND_DIR" && "$VENV_DIR/bin/pytest" -v)
    echo "[PACT] Running frontend Vitest + production build..."
    (cd "$FRONTEND_DIR" && npm test && npm run build)
    ;;

  stop)
    echo "[PACT] Stopping Docker Compose services..."
    (cd "$ROOT_DIR" && docker compose down)
    ;;

  help|-h|--help)
    usage
    ;;

  *)
    echo "[PACT] Unknown command: $MODE" >&2
    usage
    exit 1
    ;;
esac
