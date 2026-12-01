# Architecture

DocuMind AI is a **modular monolith** with a background worker: one FastAPI application, one Celery worker
pool and one Next.js web app, sharing PostgreSQL (with pgvector) and Redis. There are no microservices; the module
boundaries below are enforced by code organisation and a single authorization layer.

```
 Browser ──► Next.js (App Router, React 19, TanStack Query)
               │  same-origin rewrite /api/v1/* (httpOnly refresh cookie stays first-party)
               ▼
 FastAPI ──► Auth & RBAC ──► services ──► AI/RAG layer ──► PostgreSQL + pgvector
   │          (JWT + rotating      (workspaces, KBs, docs,   (parsers, chunkers,     (relational data, HNSW vectors,
   │           refresh tokens)      chat, search, eval,       embeddings, retrieval,   GIN full-text index)
   │                                reports, agents, audit)   rerank, generation,
   │                                                          validation, agents)
   ├─ SSE streams (chat tokens, processing status, workflow progress)
   └─ Celery (Redis broker) ──► ingestion · evaluation runs · LangGraph workflows · report generation
                                     │
                                     └─► object storage (local FS or S3/MinIO) · LLM providers (optional)
```

## Repository layout

```
backend/
  app/
    api/v1/        HTTP routers (auth, workspaces, knowledge_bases, documents, chat, search, intelligence,
                   evaluations, reports, analytics, demo, system)
    core/          config, db, security (argon2id, JWT), deps, errors, logging, redis/rate limiting
    models/        SQLAlchemy 2 models (28 tables)
    schemas/       Pydantic v2 request/response models
    services/      access (authorization), auth, documents, storage, chat, rag, agents, reports, audit, email
    ai/
      ingestion/   validation (magic bytes, zip-bomb, ClamAV hook), structure-preserving parsers, pipeline
      chunking/    structure / recursive / semantic / parent-child chunkers, table-aware splitting
      embeddings/  fastembed (ONNX, default), sentence-transformers, OpenAI, hash (tests)
      reranking/   cross-encoder (ONNX) + lexical fallback
      retrieval/   the retrieval engine (planning, dense, sparse, RRF, rerank, MMR, adaptive, selection)
      generation/  prompt construction, extractive fallback, citation validation, evidence rubric
      providers/   LLM providers over httpx (OpenAI, OpenAI-compatible, Ollama, Gemini, Anthropic)
      agents/      LangGraph workflows: research, analysis, summary, comparison, extraction, timeline, verification
      evaluation/  metrics + evaluation runner
      intelligence.py  deterministic utilities (dates, entities, keywords, extractive summary, diffing)
      security.py  prompt-injection detection, source wrapping, link neutralisation
    workers/       Celery app + tasks
    demo/          fictional demo corpus generator
  migrations/      Alembic (initial schema + pgvector HNSW partial indexes)
  tests/           81 pytest tests (API, integration, security, unit)
frontend/
  app/(auth)/      login, register, forgot/reset password, verify email
  app/(app)/       dashboard, knowledge-bases, documents, chat, search, research, compare, intelligence,
                   reports, evaluation, experiments, inspector, analytics, settings
  components/      app shell, markdown + citations, documents, search, analytics, agents, config forms, metrics
  lib/             API client (token refresh, SSE, uploads), auth context, formatters
  tests/           Vitest unit tests + Playwright end-to-end journey
scripts/           dev.sh, smoke_test.py (17-step live journey), export_openapi.py
infrastructure/    Postgres init (extensions + test database)
docs/              this documentation, OpenAPI schema, screenshots
```

## Request lifecycle & cross-cutting concerns

- **Request context middleware** assigns a request id (or accepts `X-Request-ID`) and a W3C-compatible trace id
  (`traceparent`), logs method/path/status/latency, and sets security headers (`nosniff`, `DENY` framing,
  referrer and permissions policies, `no-store` on API responses).
- **Errors** use one envelope: `{"error": {"code", "message", "details", "request_id"}}`. Unhandled exceptions are
  logged with a stack trace and returned as a generic 500 — internals never reach the client.
- **Logging** is structured (JSON with `LOG_JSON=true`), carrying `request_id` and `trace_id` via contextvars.
- **Observability**: per-stage timings for every retrieval run (stored and shown in the Retrieval Inspector), LLM and
  embedding usage records (tokens, latency, success, cost when `LLM_PRICING` is set), ingestion stage timings, and
  optional LangSmith tracing (`LANGSMITH_API_KEY`) for LangGraph runs. `/api/v1/health/live` and `/health/ready`
  (database, Redis, worker ping) support orchestration probes.

## Authentication & authorization

- Passwords hashed with **argon2id**; a constant-time dummy verification equalises timing for unknown emails.
- **Access tokens**: 15-minute HS256 JWTs bound to a server-side session id (revocation takes effect immediately).
- **Refresh tokens**: opaque, stored only as SHA-256 hashes, rotated on every use, delivered as an httpOnly,
  SameSite=Strict cookie scoped to `/api/v1/auth`. Replaying a rotated-out token after a 30 s grace window revokes
  every session of that user (theft detection). Cookie-authenticated endpoints additionally require the
  `X-Requested-With: documind` header (CSRF defence).
- Password reset and email verification use single-use hashed tokens with expiry; responses never reveal whether
  an account exists.
- **RBAC** per workspace: `owner > admin > member > viewer`. All resource access goes through
  `services/access.py`, which loads the resource, resolves its workspace and checks membership; non-members get
  **404** (IDOR protection). Retrieval scopes (KB and document ids supplied by clients) are validated against the
  caller's workspace before any query runs. Conversations are additionally private to their author.
- Rate limiting (Redis fixed window, in-memory fallback) on login, registration, password reset, chat, search and
  workflow creation.

## Data model (PostgreSQL)

28 tables, UUID primary keys, foreign keys with explicit `ON DELETE` behaviour, check constraints for enums and
indexes for every hot path. JSONB is used only for genuinely flexible data (parser metadata, configs, stage traces).

| Area | Tables | Notes |
| --- | --- | --- |
| Identity | `users`, `user_sessions`, `auth_tokens` | case-insensitive unique email index; hashed refresh/reset tokens |
| Tenancy | `workspaces`, `workspace_members` | composite PK (workspace, user); role check constraint |
| Knowledge | `knowledge_bases` | locked embedding (provider, model, dim); chunking/retrieval config validated by Pydantic |
| Documents | `documents`, `document_versions`, `processing_jobs`, `document_pages` | versioned originals; per-job stage timings, warnings, cancel flag |
| Index | `chunks`, `chunk_embeddings` | `chunks.tsv` is a **generated** `tsvector` (section weighted A, content B) with a GIN index; parent/child self-FK; `chunk_embeddings(chunk_id, model)` with `dim` column |
| Chat | `conversations`, `messages`, `message_citations` | citations snapshot title/page/excerpt so history survives re-indexing |
| Retrieval trace | `retrieval_executions`, `retrieval_results` | every stage of every run (dense/sparse/hybrid/rerank/selected) |
| Evaluation | `evaluation_datasets`, `evaluation_questions`, `evaluation_runs`, `evaluation_results`, `experiments`, `experiment_configs` | runs store a full configuration snapshot for reproducibility |
| Reports & agents | `reports`, `report_sections`, `agent_runs` | agent runs persist typed graph state (checkpoint) and step log |
| Governance | `audit_logs`, `usage_records` | audit trail of security-relevant actions; model usage and cost |

**Vector storage.** One `vector` column holds embeddings of any dimension, but each dimension gets its own HNSW
*partial expression index* — e.g. `USING hnsw ((embedding::vector(384)) vector_cosine_ops) WHERE dim = 384`. Queries
always filter on the knowledge base's `(model, dim)` and use the same cast, so the planner uses the matching index and
vectors of different models are never compared. Changing a KB's embedding model drops its vectors and re-embeds.

**Deletion.** Deleting a document removes the stored files (all versions), pages, chunks, embeddings and full-text
entries (FK cascades + storage prefix delete), scrubs derived excerpts from chat citations and inspector snapshots,
and removes the document from evaluation gold labels. KB and workspace deletion do the same for everything inside.

## Background processing

Celery workers (Redis broker, `acks_late`, prefetch 1, time limits) run four task types on dedicated queues:
ingestion, evaluation runs, LangGraph workflows and report generation. Jobs store status/progress in Postgres, which
the UI follows over SSE (`/documents/events`) or polling. Cancellation is cooperative (checked between pipeline stages
and graph nodes). A failed enqueue (broker down) marks the job failed with a retryable message rather than leaving it
queued forever. Tests run tasks eagerly.

## Frontend architecture

- Next.js 16 App Router with Cache Components. The marketing and auth pages are static; the authenticated area is a
  client-rendered SPA behind one `Suspense` boundary (`app/(app)/layout.tsx` → `AppGate`), because the access token
  lives only in memory.
- `/api/v1/*` is rewritten to FastAPI so the refresh cookie is first-party; no CORS in production.
- `lib/api.ts`: fetch wrapper with single-flight refresh on 401, proactive refresh before expiry, a typed error
  class, XHR uploads with real progress, `fetch`-based SSE parsing for POST streams, and `EventSource` helpers.
- TanStack Query for server state (polling while jobs run, SSE-driven invalidation), React Hook Form + Zod for forms
  (the password policy mirrors the backend), shadcn/ui (Radix) components, Recharts for analytics.
- Markdown answers are rendered with `react-markdown` + `rehype-sanitize`; images are never rendered and external
  links get `noopener noreferrer`, closing the markdown-image exfiltration channel.

## Key technical decisions

| Decision | Rationale |
| --- | --- |
| Modular monolith + Celery | One deployable, clear module boundaries, background work isolated from request latency. |
| Postgres for vectors *and* keyword search | Transactional consistency between chunks, vectors and the full-text index; no second datastore to sync. |
| ONNX embeddings/reranker (fastembed) by default | Same Hugging Face models as Sentence Transformers at a fraction of the install size; fast on CPU. |
| Own LLM provider layer over httpx | Precise control of streaming, retries, usage accounting and the prompt-injection boundary; LangGraph used where orchestration adds value (agents). |
| Extractive mode when no LLM is configured | The app is fully usable offline and never pretends a quote is a generated answer. |
| Deterministic evaluation first | Reproducible numbers; the LLM judge is optional and reported in separate columns. |
| Evidence quality instead of a confidence % | A % would imply calibration we don't have; the rubric is explicit and auditable (see RAG.md). |
