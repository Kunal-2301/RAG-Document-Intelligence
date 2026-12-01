# Setup, deployment & troubleshooting

## Requirements

| Mode | Needs |
| --- | --- |
| Local development | Docker (for Postgres + Redis), Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node 24, ~2 GB disk (deps + ~150 MB of ONNX models), 8 GB RAM |
| Full Docker stack | Docker with ≥ 4 GB memory for the VM, ~2.5 GB of images |
| Optional | An LLM provider key or a local Ollama; Tesseract for OCR outside Docker (`brew install tesseract` / `apt-get install tesseract-ocr`) |

No GPU is required. Embeddings and reranking run on CPU via ONNX Runtime.

## Local development

```bash
cp .env.example .env                       # then set SECRET_KEY (and optionally an LLM key)
docker compose up -d postgres redis        # Postgres+pgvector on :5433, Redis on :6380

cd backend
uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/alembic upgrade head
cd ../frontend && npm install && cd ..

scripts/dev.sh                             # API :8000, worker (+beat), web :3000 — logs in data/logs/
# or choose ports:  API_PORT=8010 WEB_PORT=3010 scripts/dev.sh
```

Open http://localhost:3000, register, and click **Load demo data** on the dashboard. The first ingestion downloads
the embedding (67 MB) and reranker (80 MB) models into `data/models/`. The API and worker also warm them up at
startup.

**Running pieces individually**

```bash
cd backend
.venv/bin/uvicorn app.main:app --reload --port 8000
.venv/bin/celery -A app.workers.celery_app worker -Q ingestion,ai,default --pool=threads --concurrency=3 --beat
cd ../frontend && API_INTERNAL_URL=http://127.0.0.1:8000 npx next dev
```

On macOS use `--pool=threads` (forking after native ONNX libraries load is unsafe there); Linux/Docker uses the
default prefork pool. For quick experiments without a worker, set `CELERY_EAGER=true` to run jobs inline (requests then
block until processing finishes).

## Full stack with Docker Compose

```bash
cp .env.example .env    # set SECRET_KEY; keep DATABASE_URL/REDIS_URL — compose overrides them for containers
docker compose --profile app up -d --build
# ports are configurable:  API_PORT=8010 WEB_PORT=3010 docker compose --profile app up -d
```

Services: `postgres` (pgvector), `redis`, `api` (runs `alembic upgrade head`, then uvicorn), `worker` (Celery + beat,
Tesseract included), `web` (Next.js standalone). Uploaded files and models live in the `appdata` volume. Add
`--profile s3` to start MinIO and set `STORAGE_BACKEND=s3` (requires the `s3` extra in the image).

To bake the models into the image (offline or air-gapped hosts), build with
`docker compose build --build-arg PRELOAD_MODELS=1 api`.

The `web` image resolves `/api/v1/*` → `API_INTERNAL_URL` **at build time** (Next.js rewrites); rebuild it if the API
address changes.

## Production checklist

- `ENVIRONMENT=production`, a random `SECRET_KEY` (≥ 32 chars — the app refuses to start otherwise),
  `COOKIE_SECURE=true` behind HTTPS, `LOG_JSON=true`.
- `PUBLIC_APP_URL` set to the public origin (used in emails); `CORS_ORIGINS` only needed if the API is called from
  another origin. With the built-in rewrite, the browser only talks to the web origin.
- SMTP configured for verification and password-reset emails.
- Terminate TLS at a reverse proxy/load balancer. Keep idle timeouts ≥ 60 s for `/api/v1/*` and disable response
  buffering for SSE (the API sends `X-Accel-Buffering: no` and keep-alive comments every 10 s).
- Managed Postgres with pgvector ≥ 0.8; size `shared_buffers` and memory for the HNSW indexes; schedule `VACUUM
  ANALYZE` after large re-indexes.
- Run ≥ 2 workers for availability; `worker_prefetch_multiplier=1` and `acks_late` mean a crashed worker's job is
  redelivered. Run exactly one beat scheduler (`--beat` on a single worker or a dedicated `celery beat`).
- Optional: `CLAMAV_HOST` for malware scanning (fails closed in production), `LANGSMITH_API_KEY` for tracing,
  `LLM_PRICING` for cost estimates, `STORAGE_BACKEND=s3`.
- Disable demo mode for real tenants: `DEMO_MODE_ENABLED=false`.

## Monitoring

- Health: `GET /api/v1/health/live` (process up) and `GET /api/v1/health/ready` (database, Redis, worker ping; 503
  when degraded).
- Logs: structured JSON with `request_id` and `trace_id` (accepts incoming `traceparent`/`X-Request-ID`); every
  response echoes `X-Request-ID`, which also appears in error bodies.
- In-app: **Analytics** (ingestion success rate, latency per stage, p95 processing, query volume, evidence-quality
  distribution, model usage/cost), **Retrieval Inspector** (per-request stage timings), **Settings → Audit log**.
- Suggested alerts: readiness failures, ingestion failure rate, p95 retrieval latency, LLM error rate (usage records
  with `success=false`), queue depth (`redis-cli llen ingestion`).

## Backups & restore

```bash
# database (includes vectors and the full-text index)
docker compose exec -T postgres pg_dump -U documind -Fc documind > backup-$(date +%F).dump
# restore into an empty database
docker compose exec -T postgres pg_restore -U documind -d documind --clean --if-exists < backup-2026-01-01.dump
# files (local storage backend)
docker run --rm -v documind_appdata:/data -v "$PWD":/backup alpine tar czf /backup/appdata.tgz /data/storage
```

Back up the database and the storage volume/bucket together; models can be re-downloaded. To rebuild only the
search index (e.g. after changing chunking), use **Re-index all** on a knowledge base.

## Demo environment

Demo mode (`DEMO_MODE_ENABLED=true`) lets any user load a clearly labelled fictional corpus (11 documents across all
formats), a 10-question evaluation dataset and three preset configurations, and remove them again from **Settings →
Demo data**. For a public demo, combine it with registration rate limits and periodic workspace cleanup (retention).

## Running the test suites

```bash
# backend: 83 tests (uses the documind_test database created by infrastructure/postgres/init.sql)
cd backend && .venv/bin/pytest
.venv/bin/ruff check app tests migrations && .venv/bin/ruff format --check app tests migrations

# frontend
cd frontend && npm run lint && npm run typecheck && npm test && npx next build

# against a running stack (real worker + models):
backend/.venv/bin/python scripts/smoke_test.py --base http://localhost:3000     # 17-step API journey
cd frontend && E2E_BASE_URL=http://localhost:3000 npx playwright test            # browser journey + screenshots
```

Playwright uses the installed Google Chrome (`PW_CHANNEL=chrome`); CI uses Playwright's Chromium
(`PW_CHANNEL=chromium`).

## Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| `connection refused` on 5433 / 6380 | Infra not running: `docker compose up -d postgres redis`. If Docker Desktop stopped, start it again. |
| Address already in use (8000/3000) | Another app uses the port: `API_PORT=8010 WEB_PORT=3010 scripts/dev.sh` (or the same variables for compose). |
| Documents stay **queued** | No worker is consuming: start the worker (`/api/v1/health/ready` shows `"worker": "unavailable"`), or set `CELERY_EAGER=true` for inline processing. |
| Document **failed**: "requires OCR … Tesseract is not installed" | Install Tesseract locally or use the Docker worker (it includes Tesseract). |
| First upload or first question is slow | Models are being downloaded/loaded (~150 MB, once). Check `data/models/`; warm-up runs at startup. |
| Answers say **Extractive answer** | No LLM provider is configured. Add `OPENAI_API_KEY` (or Gemini/Anthropic/Ollama settings) to `.env` and restart the API and worker. Settings → AI shows which providers are detected. |
| `value is not a valid email address` for `@x.local` | Reserved TLDs are rejected by design; use a real-looking domain. |
| Chat stream cut off behind a proxy | Ensure the proxy doesn't buffer SSE and allows ≥ 60 s idle; the API sends keep-alives every 10 s. |
| `Unsupported embedding dimension` | Only 384/768/1024/1536-dimensional models have HNSW indexes; add an index in a migration for other sizes. |
| Docker build or containers die on macOS | Docker Desktop's VM is out of memory; give it ≥ 4 GB, build images one at a time (`docker compose build api`, then `web`). |
| Frontend calls the wrong API after changing ports | Rewrites are resolved at build time: rebuild with `API_INTERNAL_URL=...` (`next build` or the `web` image). |
| Tests fail with `database "documind_test" does not exist` | The init script runs only when the Postgres volume is first created: `docker compose exec postgres createdb -U documind documind_test`. |
