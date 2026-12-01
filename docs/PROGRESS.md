# Progress & definition of done

Status is reported only where it was **verified**: by automated tests (backend pytest, frontend Vitest), by the
17-step live smoke test (`scripts/smoke_test.py`) against the real worker and models, by the Playwright browser
journey, or by running the Docker stack. Last full verification: all of these passed against both the local
processes and the Docker Compose stack.

| Suite | Result |
| --- | --- |
| Backend pytest | 83 passed, 84% line coverage |
| Backend lint | `ruff check` and `ruff format --check` clean |
| Backend types | mypy advisory: 192 findings, mostly SQLAlchemy `Optional` narrowing from `db.get()`; no known runtime defects among the ones reviewed |
| Frontend | ESLint clean, `tsc` clean, 15 Vitest tests passed, `next build` successful (32 routes) |
| Live smoke test | 17/17 steps passed (local stack, and Docker Compose stack) |
| Playwright | 2/2 passed in Chrome (local stack, and Docker Compose stack) |
| Migrations | upgrade → downgrade base → upgrade round trip clean |
| Docker | `documind-backend` (1.21 GB, includes Tesseract) and `documind-web` (304 MB) build; the full `--profile app` stack runs healthy |

## Phase 0: audit findings and deviations

| Finding | Consequence |
| --- | --- |
| Empty repository | Greenfield build |
| macOS arm64, 8 GB RAM, Docker Desktop (4 GB VM), initially ~4 GB free disk | CPU-only ONNX models, shared package stores, lean images |
| Python 3.13 (no 3.12) | Targets `>=3.12`; developed and tested on 3.13 |
| No LLM keys and no Ollama | Full provider layer, plus an **extractive mode** that never pretends to generate |
| No local Tesseract | OCR implemented and tested in the Docker image; locally it reports "unavailable" clearly |

| Requested | Used | Why |
| --- | --- | --- |
| Sentence Transformers as default | `fastembed` (ONNX) running the same Hugging Face models; Sentence Transformers kept as an optional provider (`.[torch]`) | About 1 GB smaller, faster on CPU |
| pandas | `csv` + `openpyxl` | Keeps row and cell references; smaller install |
| BM25 | PostgreSQL full-text search (`ts_rank_cd`, OR semantics, weighted sections) | Transactional with the chunks, indexed, no second store |
| LangChain for LLM calls | Own httpx provider layer; LangGraph for agents; LangChain text splitters for recursive chunking | Control over streaming, retries, usage accounting and the injection boundary |
| MinIO by default | Local storage by default; S3/MinIO backend plus compose profile `s3` | Disk budget |
| WebSockets | Server-sent events | One-way streams only; works through the Next.js rewrite; simpler |

## Definition of done

### Infrastructure
- [x] Application starts with documented commands (`scripts/dev.sh`, `docker compose --profile app up`)
- [x] Docker Compose works (full stack verified with the smoke test and Playwright)
- [x] Database migrations work (round trip tested; CI repeats it)
- [x] Health checks work (`/health/live`, `/health/ready` with DB, Redis and worker checks; container health checks)
- [x] Environment configuration documented (`.env.example`, docs/DEPLOYMENT.md)

### Authentication
- [x] Users can register and log in (API tests and browser journey)
- [x] Protected routes work (API 401 tests; UI redirect test)
- [x] Authorization tested (RBAC roles, viewer write attempts, owner protections)
- [x] Workspace isolation tested (every resource type; scope smuggling attempts)

### Documents
- [x] Upload works (multi-file, real progress, validation errors per file)
- [x] Supported formats processed (all 11 demo files: PDF, DOCX, XLSX, PPTX, CSV, HTML, MD, TXT; images via OCR in Docker)
- [x] Processing status visible (SSE + polling; per-stage timings)
- [x] Failed jobs can be retried; active jobs can be cancelled; documents re-processed; new versions uploaded
- [x] Documents can be deleted (files, pages, chunks, embeddings and index removed; derived excerpts scrubbed)
- [x] Document preview works (PDF page rendering with citation highlight, extracted text, chunks, metadata)

### RAG
- [x] Chunking (structure, recursive, semantic, parent-child; table-aware)
- [x] Embeddings generated (ONNX bge-small; per-model/dimension isolation)
- [x] Dense, sparse and hybrid retrieval (each verified to find the right document)
- [x] Reranking (cross-encoder; lexical fallback)
- [x] Metadata filtering (document, type, date, section, page, tags)
- [x] Citation generation and validation (unknown markers removed, unsupported claims and wrong numbers flagged)
- [x] Insufficient evidence handled (deterministic rubric; explicit "couldn't find evidence")

### AI
- [x] Chat works; streaming works (SSE tokens, cancellation persisted, keep-alive heartbeats)
- [x] Multi-document and multi-KB queries
- [x] Summarization (six types, multi-document)
- [x] Structured extraction (templates and custom schemas, Pydantic validation, bounded repair loop)
- [x] Comparison (typed diffs plus side-by-side view)
- [x] Research workflow (plan approval, bounded gap-filling, synthesis, verification)
- [x] Verification workflow (deterministic + optional LLM judge)
- [ ] **Generated (LLM) answers verified against a real provider**: covered by unit/integration tests with a
      deterministic fake LLM that exercises planning, streaming, JSON repair, judging and hallucination handling.
      No real provider was available in this environment; adding a key in `.env` enables it.

### Evaluation
- [x] Datasets can be created (manually, or imported from JSON/CSV) and exported
- [x] Evaluation runs work (full pipeline, per-question results, cancel)
- [x] Retrieval metrics (Precision, Recall, Hit and NDCG at K, MRR, doc recall; unit-tested formulas)
- [x] Answer evaluation (faithfulness, fact recall, F1, relevance, citation metrics, hallucination indicators, optional judge)
- [x] Results can be compared (metric table with best values, config diff, per question)
- [x] Experiment configurations saved, with full reproducibility snapshots per run

### Frontend
- [x] All core pages functional (landing, auth ×5, dashboard, KBs, KB detail ×7 tabs, documents, viewer, chat,
      search, research, compare, analyze & extract ×4, reports, evaluation ×4, experiments ×2, inspector ×2,
      analytics, settings ×7)
- [x] Responsive layout (mobile navigation sheet, responsive tables and grids; mobile screenshot)
- [x] Loading, error and empty states throughout
- [x] Accessibility considered (labels on inputs and icon buttons, skip link, `aria-live` for streaming,
      keyboard-operable menus, dialogs and upload zone, sufficient contrast). No formal audit has been run.
- [x] No dead buttons: actions either work or are disabled with an explanation

### Security
- [x] Secure authentication (argon2id, rotating refresh tokens with reuse detection, CSRF header, rate limits)
- [x] Tenant isolation (central authorization, 404 semantics, tested)
- [x] File validation (magic bytes, zip bombs, sanitised names, ClamAV hook)
- [x] Prompt-injection protections (detection, data boundary, output neutralisation, sanitised rendering; tested)
- [x] Secrets not exposed (env-only; capabilities endpoint verified to contain no keys)
- [x] Data deletion works (documents, KBs, workspaces, conversations; retention purge)
- [x] Security tests exist (`tests/test_security.py`, isolation tests, auth tests)

### Quality
- [x] Backend tests pass (83)
- [x] Frontend tests pass (15)
- [x] E2E tests pass (Playwright journey and 17-step smoke test)
- [x] Linting passes (Ruff, ESLint, tsc)
- [x] No known critical errors
- [x] Documentation complete (README, architecture, RAG, security, API, deployment, troubleshooting)

## Notable fixes found by testing the running system

| Found by | Issue | Fix |
| --- | --- | --- |
| Live smoke test | Extractive citations were rejected because the attribution ("Report 2024, page 1") contained numbers absent from the passage | Numbers belonging to the cited source's own title or location are not treated as claims (regression test added) |
| Screenshot review | Plain-text files lost their structure; "Lidar supply"/"Action items" were merged into paragraphs | Conservative heading detection for `.txt` (test added) |
| Screenshot review | The viewer highlighted the cited passage below the fold | The render endpoint reports the highlight position; the viewer scrolls to it |
| Experiment lab | Hybrid + rerank under-performed dense-only (composite 0.859 vs 0.912) | The reranker now sees the title/section header (composite 0.938); see docs/RAG.md §7 |
| Docker smoke test | Chat streams were cut after 30 s of silence by the Next.js rewrite proxy on a cold container | SSE keep-alive heartbeats every 10 s, plus model warm-up at API/worker start (test added) |

## Known limitations

- **No real LLM was available during development.** LLM code paths are tested with a deterministic fake provider
  (planning, streaming, JSON-mode repair, the judge and hallucination handling) and with the HTTP wire formats as
  documented by each provider. Run the smoke test after configuring a key to validate a specific provider and model.
- Default models are small and English-centric; the MS-MARCO cross-encoder is weaker on table rows and slide
  fragments. Sparse search uses the Postgres `english` text configuration.
- Faithfulness and citation-support checks are lexical/embedding heuristics, not NLI models; good paraphrases can be
  under-credited.
- Chunking and embedding-model changes require re-indexing a knowledge base; experiments compare query-time
  configurations and record the index settings in each snapshot.
- The evaluation demo dataset has 10 questions, so differences of one question move hit@5 by 10 points.
- Workspace invitations require an existing account. Email delivery requires SMTP (development writes links to the
  log). Email verification is not enforced for app use.
- OCR needs Tesseract (bundled in the Docker image only); scanned-PDF OCR runs at 200 dpi on CPU and is slow for large
  documents.
- Agent workflows checkpoint state per node in Postgres but do not resume automatically after a worker crash
  (the run is marked failed and can be re-run). Research approval resumes from the stored checkpoint.
- mypy runs as an advisory CI step (192 findings, dominated by ORM `Optional` narrowing).
- Accessibility follows good practice but has not had a formal WCAG audit; no automated axe checks yet.
