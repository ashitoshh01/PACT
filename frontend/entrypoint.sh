#!/usr/bin/env sh
set -eu

export PORT="${PORT:-80}"
BACKEND_CLEAN="${BACKEND_URL:-http://backend:8000}"
export BACKEND_URL="${BACKEND_CLEAN%/}"

envsubst '${PORT} ${BACKEND_URL}' < /etc/nginx/nginx.conf.template > /etc/nginx/conf.d/default.conf

exec nginx -g "daemon off;"
