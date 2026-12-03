#!/usr/bin/env sh
set -eu

echo "[PACT] Running database migrations..."
alembic upgrade head

echo "[PACT] Seeding demo workspace (idempotent)..."
python -m app.seed.seed_data

echo "[PACT] Starting FastAPI server..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 1
