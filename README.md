# DocuMind AI

**Your documents. Connected intelligence.**

DocuMind AI is a document intelligence platform built on advanced retrieval-augmented generation (RAG). Upload PDFs,
Word files, spreadsheets, slides, HTML, Markdown and scanned images into knowledge bases. You can then ask questions
and get **evidence-backed answers with citations that click through to the highlighted source passage**. You can
also compare document versions, extract structured data, run research workflows, generate reports, and **measure**
retrieval and answer quality in an evaluation lab.

It is a working application, not a mock-up: FastAPI + PostgreSQL/pgvector + Celery on the backend, Next.js 16 on
the frontend, real ONNX embedding and cross-encoder models on CPU, and LangGraph agent workflows. It is covered by
83 backend tests, 15 frontend unit tests, a 17-step live smoke test and a Playwright browser journey.

![Chat with cited answer](docs/screenshots/05-chat-cited-answer.png)

| Document viewer: cited passage highlighted | Retrieval inspector |
| --- | --- |
| ![viewer](docs/screenshots/07-document-viewer-highlight.png) | ![inspector](docs/screenshots/08-retrieval-inspector.png) |
| **Contract comparison: typed changes, side by side** | **Experiment leaderboard** |
| ![compare](docs/screenshots/11-comparison-side-by-side.png) | ![experiments](docs/screenshots/13-experiment-leaderboard.png) |

More screenshots are in [`docs/screenshots/`](docs/screenshots). All of them come from the running app, captured by
the Playwright journey.

## What it does

- **Ingestion for 11 formats**: PDF (layout-aware headings, tables, scanned-page OCR), DOCX, PPTX (slides and
  speaker notes), XLSX/CSV (sheet-, header- and row-aware), HTML (hidden-text removal), Markdown, TXT and images.
  Processing runs in the background with live status, retry, cancel, re-process and versioning.
- **Configurable chunking**: structure-aware (default), recursive, semantic and parent-child, all table-aware, with
  rich chunk metadata.
- **Hybrid retrieval pipeline**: LLM query planning (condense, rewrite, multi-query, decomposition); dense pgvector
  HNSW search plus Postgres full-text search; weighted Reciprocal Rank Fusion; cross-encoder reranking; MMR
  diversity; sub-question coverage; bounded adaptive retrieval; SQL-level metadata filters; and parent-context
  expansion.
- **Grounded answers**: streaming SSE chat in seven answer styles, with a hardened prompt boundary against
  prompt-injection. Citations are deterministically validated: unknown markers are removed and claims, including
  numbers, are checked against their sources. A LangGraph verification agent reviews answers, and **evidence
  quality** (strong, moderate, weak or insufficient) comes from the reranker plus citation checks, not an
  LLM-reported confidence.
- **Works without an LLM**: extractive mode quotes the most relevant passages verbatim. Add an OpenAI, Gemini,
  Anthropic, OpenAI-compatible or Ollama provider to get generated answers.
- **Document intelligence (LangGraph)**: a research agent with human plan approval and bounded gap-filling;
  document analysis; multi-document comparison with typed diffs (numbers, dates, removed clauses); schema-validated
  extraction with a repair loop; timelines; and summaries.
- **Reports**: eight templates, per-section evidence and citations, inline editing, section regeneration, and export
  to Markdown, PDF and DOCX.
- **Evaluation lab and experiments**: datasets with expected sources and facts (JSON/CSV import and export).
  Metrics include Precision, Recall, Hit and NDCG at K, MRR, faithfulness, fact recall, citation validity, coverage
  and precision, answer relevance and hallucination indicators, plus an optional LLM judge. Runs can be compared
  side by side, and every run stores a reproducible configuration snapshot.
- **Retrieval inspector**: every stage of every query, with scores, timings and citation checks.
- **Platform features**: workspaces with owner/admin/member/viewer roles, rotating refresh tokens, rate limits,
  audit logs, an analytics dashboard built from real records, retention purges, full deletion, demo mode and
  responsive layouts.

## Quick start

```bash
cp .env.example .env            # set SECRET_KEY: python3 -c "import secrets; print(secrets.token_urlsafe(48))"

# Option A: everything in Docker
docker compose --profile app up -d --build        # → http://localhost:3000

# Option B: local development (hot reload)
docker compose up -d postgres redis
(cd backend && uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python -e ".[dev]" && .venv/bin/alembic upgrade head)
(cd frontend && npm install)
scripts/dev.sh                                    # → http://localhost:3000 (API docs: http://localhost:8000/api/docs)
```

Then register, click **Load demo data** on the dashboard (fictional documents, an evaluation dataset and preset
configurations), and try asking: *"Which supplier provided most of the lidar units, and what share?"*

To enable generated answers, set one provider in `.env` (for example `OPENAI_API_KEY=…` or
`OLLAMA_BASE_URL=http://localhost:11434`) and restart the API and worker. Ports, troubleshooting and production
settings are covered in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Architecture

```
Next.js 16 (App Router, TanStack Query) ──/api/v1 rewrite──► FastAPI ──► services ──► RAG layer ──► PostgreSQL + pgvector
                                                              │  SSE        (auth/RBAC, docs,        (parsers, chunkers,      (relational, HNSW, FTS)
                                                              │             chat, eval, reports)     embeddings, retrieval,
                                                              └─► Celery workers (Redis) ──►        rerank, generation,  ──► storage (local / S3)
                                                                  ingestion · eval · agents · reports  validation, agents)  ──► LLM providers (optional)
```

| Layer | Technology |
| --- | --- |
| Frontend | Next.js 16, React 19, TypeScript, Tailwind CSS 4, shadcn/ui (Radix), TanStack Query, React Hook Form + Zod, Recharts, react-markdown + rehype-sanitize |
| Backend | Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, Celery + Redis |
| Data | PostgreSQL 16, pgvector (per-dimension HNSW partial indexes), generated `tsvector` + GIN |
| AI | fastembed/ONNX (`BAAI/bge-small-en-v1.5`, `ms-marco-MiniLM-L-6-v2` cross-encoder), LangGraph, LangChain text splitters, LLM providers over httpx |
| Parsing | PyMuPDF, pdfplumber, python-docx, python-pptx, openpyxl, BeautifulSoup, Tesseract (pytesseract) |
| Quality | pytest, Ruff, mypy (advisory), Vitest + Testing Library, Playwright, GitHub Actions |

**Documentation**

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, data model (28 tables), auth, background jobs, frontend, design decisions
- [docs/RAG.md](docs/RAG.md): ingestion, chunking, the retrieval pipeline and why each ranking step exists, citation validation, the evidence rubric, agents, **evaluation methodology**, and an evaluation-driven fix
- [docs/SECURITY.md](docs/SECURITY.md): threat model, tenant isolation, prompt-injection defences, uploads, deletion and retention
- [docs/API.md](docs/API.md): all 112 endpoints (plus [`openapi.json`](docs/openapi.json); interactive docs at `/api/docs`)
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): setup, Docker, production checklist, monitoring, backups, troubleshooting
- [docs/PROGRESS.md](docs/PROGRESS.md): definition-of-done checklist with verified status, deviations and known limitations

## Testing

```bash
cd backend && .venv/bin/pytest                    # 83 tests: auth, RBAC, tenant isolation, ingestion of every format,
                                                  # retrieval, chat/SSE, citations, agents, evaluation, reports, security
cd frontend && npm run lint && npm run typecheck && npm test && npx next build
backend/.venv/bin/python scripts/smoke_test.py --base http://localhost:3000   # 17-step journey on a live stack
cd frontend && E2E_BASE_URL=http://localhost:3000 npx playwright test           # browser journey in Chrome
```

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs backend lint, tests and a migration round trip,
plus frontend lint, type checks, tests and build, and a full-stack E2E job with real models.

## Evaluation-driven engineering

The experiment lab exposed a real ranking flaw. The cross-encoder saw raw chunks while the embeddings saw
"title — section" headers, so facts that lived only in titles (for example "*amended* agreement" or a slide called
"*Atlas-4*") were demoted. Feeding the reranker the same header raised the hybrid pipeline's composite score from
**0.859 → 0.938** (MRR 0.762 → 0.883, hit@5 0.90 → 1.00) on the demo dataset. The details are in
[docs/RAG.md §7](docs/RAG.md#7-evaluation-driven-improvement-reranker-context).

## Known limitations

- The default models are small and English-centric; the cross-encoder is weaker on spreadsheet rows and slide
  fragments.
- Faithfulness and support checks are lexical/embedding heuristics, not entailment models.
- Experiments vary query-time parameters; changing chunking or the embedding model requires re-indexing a knowledge
  base. The run snapshot records which settings produced each result.
- Workspace invitations require the invitee to have an account; email delivery needs SMTP (in development, links
  are written to the log).
- mypy is advisory: most findings are SQLAlchemy `Optional` narrowing.

The full list is in [docs/PROGRESS.md](docs/PROGRESS.md#known-limitations).

All demo content (Northwind Robotics, Helios Hospital Group and so on) is **fictional** and labelled as such.
Licensed under MIT.
