#!/usr/bin/env bash
# Start the full local stack: Postgres + Redis (Docker), API, worker, web.
# Usage: scripts/dev.sh            (API :8000, web :3000)
#        API_PORT=8010 WEB_PORT=3010 scripts/dev.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-3000}"
mkdir -p "$ROOT/data/logs"

docker compose -f "$ROOT/docker-compose.yml" up -d postgres redis
until docker compose -f "$ROOT/docker-compose.yml" exec -T postgres pg_isready -U documind >/dev/null 2>&1; do sleep 1; done
(cd "$ROOT/backend" && .venv/bin/alembic upgrade head)

pids=()
cleanup() { echo; echo "Stopping…"; kill "${pids[@]}" 2>/dev/null || true; }
trap cleanup EXIT INT TERM

(cd "$ROOT/backend" && PUBLIC_APP_URL="http://localhost:$WEB_PORT" CORS_ORIGINS="http://localhost:$WEB_PORT" \
  .venv/bin/uvicorn app.main:app --reload --port "$API_PORT" > "$ROOT/data/logs/api.log" 2>&1) & pids+=($!)
# macOS: the thread pool avoids fork-safety issues with native ONNX libraries; Linux/Docker uses prefork.
POOL=$([[ "$(uname)" == "Darwin" ]] && echo threads || echo prefork)
(cd "$ROOT/backend" && .venv/bin/celery -A app.workers.celery_app worker -Q ingestion,ai,default \
  --pool="$POOL" --concurrency=3 --beat --schedule="$ROOT/data/celerybeat-schedule" --loglevel=INFO > "$ROOT/data/logs/worker.log" 2>&1) & pids+=($!)
(cd "$ROOT/frontend" && API_INTERNAL_URL="http://127.0.0.1:$API_PORT" npx next dev -p "$WEB_PORT" > "$ROOT/data/logs/web.log" 2>&1) & pids+=($!)

echo "DocuMind AI → http://localhost:$WEB_PORT   (API docs: http://localhost:$API_PORT/api/docs)"
echo "Logs: data/logs/{api,worker,web}.log   ·   Ctrl+C to stop"
wait
