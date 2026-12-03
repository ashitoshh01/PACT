#!/usr/bin/env sh
set -eu

echo "[PACT] Running database migrations..."
alembic upgrade head

echo "[PACT] Seeding demo workspace (idempotent)..."
python -m app.seed.seed_data

PORT_TO_BIND="${PORT:-8000}"
echo "[PACT] Starting FastAPI server on port ${PORT_TO_BIND}..."
exec uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "${PORT_TO_BIND}" \
  --proxy-headers \
  --forwarded-allow-ips="*" \
  --timeout-graceful-shutdown 1
