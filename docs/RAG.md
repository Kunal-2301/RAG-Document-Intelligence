# RAG pipeline, ranking decisions & evaluation methodology

This document explains how DocuMind turns documents into evidence-backed answers, why each ranking component is
there, and how quality is measured. File references are relative to `backend/app/`.

## 1. Ingestion (`ai/ingestion/`)

```
upload → validate → store → extract (+OCR) → normalise → metadata → structure → chunk → [contextualise]
       → embed → index (vector + full text) → quality validation → complete
```

- **Validation** (`validation.py`): extension allow-list, magic-byte sniffing (a `.pdf` must contain `%PDF-`; OOXML
  must be a zip with the right part), size limit, zip-bomb guard (uncompressed size and ratio), file-name sanitising
  (storage keys are server-generated), duplicate detection by SHA-256, and a ClamAV `INSTREAM` hook (`CLAMAV_HOST`).
- **Parsers** (`parsers.py`) emit ordered *blocks* (`heading | paragraph | list | table | code | notes`) with page
  numbers instead of flat text, so later stages can respect structure:
  - **PDF** (PyMuPDF): per-page text; headings inferred from font size relative to the body size (weighted mode of
    span sizes) or bold short lines; tables via PyMuPDF's table finder (pdfplumber fallback) rendered as Markdown and
    excluded from the paragraph stream; scanned/garbled pages detected (little text + images, or >15% replacement
    characters) and OCR'd with Tesseract at 200 dpi, with per-page confidence; empty pages reported; title from
    metadata or the first heading.
  - **DOCX**: body order preserved (paragraphs and tables interleaved), heading levels from styles, list detection,
    merged-cell de-duplication in tables.
  - **PPTX**: one "page" per slide, slide title as heading, bullet levels, tables, **speaker notes**.
  - **XLSX / CSV**: one page per sheet; header row detection; data split into row blocks that keep the header and
    the Excel row numbers (`row_start`/`row_end`), plus a per-sheet summary block ("Sheet X has N rows with columns …")
    so questions about a sheet can find it.
  - **HTML**: scripts/styles/forms/iframes removed, **hidden elements (display:none, aria-hidden, zero opacity) removed
    and reported** — hidden text is a classic prompt-injection vector.
  - **Markdown / TXT**: headings, lists, tables and code fences; plain text gets a conservative heading heuristic.
  - **Images**: OCR with confidence, clearly labelled as OCR-derived.
- **Atomic indexing**: parsing, chunking and embedding run outside transactions; the final swap (delete old
  pages/chunks, insert new ones) is a single transaction, so retrieval never sees a half-indexed document and a
  cancelled re-index keeps the previous version searchable.

## 2. Chunking (`ai/chunking/chunkers.py`)

| Strategy | How it splits | When to use |
| --- | --- | --- |
| `structure` (default) | Groups blocks under their heading path; never crosses section or page boundaries; tables standalone; sentence-level overlap | Most documents; best citation precision |
| `recursive` | LangChain `RecursiveCharacterTextSplitter` per section/page | Unstructured prose |
| `semantic` | Embeds sentences (with a ±1 sentence window) and breaks where adjacent cosine distance exceeds the Nth percentile, bounded by max size | Long narrative documents with topic shifts |
| `parent_child` | Structure-aware parents (~1,200 tokens, not retrievable) split into small retrievable children; retrieval can attach the parent as context | Precise matching + broad context |

All strategies are **table-aware**: a table that doesn't fit is split by rows with the header repeated. Every chunk
stores document/workspace/KB ids, page range, section path, chunk index, kind, source type
(`text | table | sheet | slide | ocr`), content hash, parent id and format-specific metadata (sheet, rows, OCR
confidence, speaker notes, injection flags). Token counts use a fast estimate (chars/4 with a word-based floor) for
budgeting only.

**Embedding text ≠ stored text.** The vector is computed over `"{document title} — {section path}\n{context?}\n\n{content}"`
while the stored chunk stays verbatim. Isolated chunks lose context ("the term is 48 months" — *which* agreement?);
the header restores it. Optional **contextual retrieval** asks an LLM for a one-to-two-sentence situating context per
chunk, stored separately in `chunks.context`.

## 3. Retrieval (`ai/retrieval/engine.py`)

```
question → classify → plan (condense / rewrite / variants / sub-questions)
  → for each query: dense (pgvector HNSW, cosine) + sparse (Postgres FTS, ts_rank_cd), SQL metadata filters
  → weighted Reciprocal Rank Fusion
  → cross-encoder rerank (max over original + sub-questions)
  → context quality check → [one adaptive round: HyDE passage or relaxed terms]
  → MMR diversity → sub-question coverage → context selection (token budget, dedupe, parent expansion)
  → numbered sources S1..Sn + evidence level
```

| Component | Decision and reasoning |
| --- | --- |
| **Question classification** | Regex classes (comparison, summary, list, procedural, yes/no, factual) plus a complexity flag. Cheap and deterministic; decides whether decomposition is worth an LLM call. |
| **Query planning** | One LLM call returns `{standalone, rewrite, variants, sub_questions}` as JSON (bounded counts) instead of three sequential calls — lower latency and cost. Without an LLM, follow-ups are condensed deterministically by carrying over key terms from the previous user turn. The original question is always kept and always used for reranking. |
| **Dense retrieval** | Cosine similarity over HNSW (`ef_search=100`, `iterative_scan=relaxed_order` so filtered queries still return enough rows). Each query embeds once per embedding model in scope, so multi-KB chat works even if KBs use different models. |
| **Sparse retrieval** | Postgres full-text search with **OR semantics** over the question's terms and `ts_rank_cd` (cover density, normalisation 32). `websearch_to_tsquery` ANDs every term, which returns nothing for most natural-language questions; OR + cover-density ranking rewards passages matching more terms close together. Section titles are weighted above body text. |
| **Fusion: weighted RRF, k = 60** | Dense cosine and `ts_rank_cd` live on incomparable scales; RRF uses only ranks, so no score calibration is needed. k=60 is the standard value from Cormack et al. and makes the fused order robust to one retriever's noise. Per-retriever weights let experiments tilt towards dense or sparse. |
| **Metadata filters** | Applied *inside* both SQL queries (workspace, KBs, document ids, file types, upload date range, section substring, page range, JSONB tag containment) so filters reduce candidates rather than post-filtering a top-k. |
| **Cross-encoder reranking** | `ms-marco-MiniLM-L-6-v2` (ONNX) on the top 25 fused candidates; logits → sigmoid → *relevance probability*, which drives evidence quality. Each passage is scored against the original question and every sub-question and keeps the best (`rerank_by`), so a comparison's second half isn't drowned out. **The reranker sees the same title/section header as the embedder** (see §7). Top-25 keeps CPU latency at roughly 100–500 ms. |
| **Context quality check** | Counts candidates above `min_relevance` (0.2 probability). If fewer than two and adaptive retrieval is on, runs **one** extra round (bounded): an LLM-written hypothetical passage (HyDE) or, offline, a relaxed bag of content terms with doubled candidate depth. |
| **MMR (λ = 0.75)** | Penalises near-duplicate chunks (cosine between chunk embeddings, exact content-hash duplicates count as 1.0). Matters for versioned documents (v1/v2 contracts) and repeated boilerplate. λ favours relevance because the reranker is the stronger signal. |
| **Sub-question coverage** | After MMR, guarantees each sub-question contributes its best passage (if above 0.75×threshold) so multi-part questions are answered from evidence for every part. |
| **Context selection** | Token budget (default 3,500), dedupe by content hash, parent context attached once per parent. Sources are numbered S1..Sn in relevance order. |

Every run is persisted (`retrieval_executions` + per-stage `retrieval_results`) with timings; the **Retrieval
Inspector** renders it stage by stage.

## 4. Generation & citations (`ai/generation/answer.py`)

**Prompt boundary.** The system message holds the rules and the instruction hierarchy: system > KB admin
instructions > user question. Retrieved text goes only in the user turn, HTML-escaped inside
`<source id="S3" title=… location=…>` elements (so a document cannot close the element), with the explicit rule that
anything inside `<source>` is untrusted data. KB instructions are wrapped in their own element and labelled lower
priority than the safety rules.

**Rules given to the model:** use only the sources; cite every factual statement with `[S#]`; say plainly when
evidence is insufficient; surface contradictions with both citations; prefix inferences with "Inference:"; follow
the requested style (concise, detailed, executive, technical, academic, bullets, structured JSON). A note on retrieval
evidence strength is added when evidence is weak.

**Extractive mode** (no provider configured): the answer is the most query-relevant sentences quoted verbatim with
their citations, labelled as extractive. It never paraphrases, so it cannot hallucinate; it is also the fallback when
an LLM call fails.

**Citation validation** (deterministic, after every answer):
1. Markers not issued for this answer (`[S99]`) are **removed** and reported.
2. Each cited sentence must be supported by its cited source: content-term overlap (stemmed, stop-words removed),
   blended 60/40 with embedding cosine when available; threshold 0.35.
3. Numbers in the claim must appear in the cited source (or its title/location) — catches "revenue grew 45%" cited to
   a passage that says 38%.
4. Markdown images are removed and links not present in the sources are unwrapped (exfiltration guard).
5. Coverage = share of factual sentences carrying at least one valid citation.

Invalid citations are kept visible but flagged (red chip in the UI) so users see exactly what failed.

**Verification agent** (`ai/agents/verification.py`, LangGraph): deterministic check → optional LLM judge (JSON
verdict: supported / partially supported / unsupported, with unsupported claims and contradictions) → decision
(`accept | revise | regenerate`). Chat shows the recommendation; research and report workflows use it before
finalising.

### Evidence quality (not a confidence %)

The UI never shows an LLM-generated confidence number. It shows an **evidence level** computed from two signals:

| Retrieval level | Rule (relevance = cross-encoder probability) |
| --- | --- |
| strong | ≥ 2 passages with relevance ≥ 0.6, or 1 such passage plus another ≥ threshold |
| moderate | 1 passage ≥ 0.6, or ≥ 2 passages ≥ threshold (0.2) |
| weak | 1 passage ≥ threshold |
| insufficient | none |

The final level is lowered by one step when citation validity < 50% or coverage < 40%, set to *weak* when an LLM answer
has no valid citations or the verifier recommends regeneration, and set to *insufficient* when the answer itself
says the documents don't contain the answer. When reranking is disabled the relevance basis is relative RRF, which
the inspector labels as a weaker basis.

## 5. Agent workflows (`ai/agents/workflows.py`)

All workflows are LangGraph `StateGraph`s with typed, JSON-serialisable state. The runner (`services/agents.py`)
streams node updates, persists a step log and a state checkpoint after every node, checks a cancellation flag between
nodes, enforces a 15-minute deadline and records failures. Every workflow has a deterministic no-LLM path.

| Workflow | Graph | Notes |
| --- | --- | --- |
| Research | plan → *[human approval]* → research → assess gaps ⟲ (≤ 2 rounds) → synthesize → verify → finalize | Pauses with `awaiting_approval`; the user edits sub-questions; execution resumes from the checkpoint. Global citation registry across sub-answers. |
| Document analysis | load → structure → classify → summarize → suggest queries | Outline, entities (dates, money, %, orgs, people), TF-IDF keywords vs the rest of the KB, type classification (LLM or keyword rules). |
| Comparison | load → align & diff → analyze | Sections aligned by heading similarity + content overlap; token-level diff typed as number/date/text/added/removed. The LLM (if any) explains the verified diff; it never invents the values. |
| Extraction | gather evidence → extract → validate ⟲ (≤ 2 repairs) → finalize | Dynamic Pydantic model from the user's schema; validation errors are fed back for repair; each value must cite a source and be lexically supported, otherwise flagged "unverified". |
| Timeline | gather → extract dated events → refine | Deterministic date grammar (ISO, day-month-year, month-year, quarters, halves) with sort keys and precision; LLM only rewrites headlines. |
| Summary | gather → summarize (map-reduce or centroid-extractive) → validate citations | TL;DR, executive, detailed, key points, action items, section. |
| Report | per-section retrieval + grounded writing → executive summary synthesised last | Report-wide citation numbering; sections editable and regenerable individually. |

## 6. Evaluation methodology (`ai/evaluation/`)

A dataset question has: question, expected answer, expected source documents and/or chunk ids, expected facts,
difficulty and category. Runs execute the **full pipeline** with a frozen configuration and store a reproducibility
snapshot (retrieval + generation config, the KB's chunking config, embedding model/dimension, reranker model, answer
model).

**Relevance labelling** for retrieved chunks: (1) chunk ∈ expected chunk ids; else (2) chunk's document ∈ expected
documents *and* (if facts are given) the chunk contains an expected fact; else (3) the chunk contains an expected fact.
Fact matching is normalised (case, thousands separators, quotes) with an 80%-term fallback for multi-word facts that
also requires all numbers to match.

| Metric | Definition |
| --- | --- |
| Hit@K | ≥ 1 relevant chunk in the top K (over the final reranked list) |
| Precision@K | relevant in top K / K |
| Recall@K | relevant in top K / total relevant — total = gold chunk count, else relevant chunks in the pooled candidate list (TREC-style pooling) |
| MRR | 1 / rank of the first relevant chunk |
| NDCG@K | binary-gain DCG / ideal DCG with min(K, total relevant) ones |
| Doc recall@K | expected documents present in the top K |
| Faithfulness | share of answer sentences lexically supported (≥ 50% term overlap) by the selected context |
| Citation validity / coverage | from the citation validator (§4) |
| Citation precision | cited sources that are labelled relevant |
| Context relevance / precision | selected passages above the relevance threshold / labelled relevant |
| Fact recall (completeness) | expected facts present in the answer |
| Answer F1 | SQuAD-style token F1 against the expected answer |
| Answer relevance | embedding cosine between question and answer |
| Hallucination indicators | unsupported sentences, invalid citation markers, numbers in the answer absent from the context |
| LLM judge (optional) | faithfulness / correctness / completeness on 1–5, normalised; reported in separate columns |

The experiment leaderboard ranks configurations by a **composite** = mean of hit@5, MRR, NDCG@5, faithfulness, fact
recall and citation validity. All component metrics remain visible; the composite is a sorting aid, not a claim.

**Caveats.** Lexical faithfulness under-credits good paraphrases (it is conservative, which suits extractive answers);
pooled recall depends on the candidate depth; the demo dataset has 10 questions, so differences of one question move
hit@5 by 10 points. Treat small deltas as noise.

## 7. Evaluation-driven improvement: reranker context

The experiment lab surfaced a real defect. On the demo dataset, *hybrid + rerank + MMR* scored **below** dense-only:

| Configuration | Composite | Hit@5 | MRR | NDCG@5 |
| --- | --- | --- | --- | --- |
| hybrid + rerank + MMR (before) | 0.859 | 0.90 | 0.762 | 0.750 |
| dense only | 0.912 | 1.00 | 0.808 | 0.846 |
| keyword only | 0.914 | 1.00 | 0.820 | 0.864 |

The per-question view in the inspector showed why. For "What is the payment term in the **amended** Helios
agreement?", v1 and v2 chunks are textually almost identical; the word "Amended" exists only in the *document title*.
For "What payload will **Atlas-4** support?", "Atlas-4" is only the *slide title*. Embeddings saw the title/section
header (it is prepended at indexing time) but the cross-encoder saw only the raw chunk text, so reranking demoted the
right passages. Giving the reranker the same `title — section` header produced:

| Configuration | Composite | Hit@5 | MRR | NDCG@5 |
| --- | --- | --- | --- | --- |
| **hybrid + rerank + MMR (after)** | **0.938** | **1.00** | **0.883** | **0.896** |
| keyword only | 0.914 | 1.00 | 0.820 | 0.864 |
| dense only | 0.912 | 1.00 | 0.808 | 0.846 |

Lesson: every component that judges relevance must see the same context as the retriever that proposed the
candidate.

## 8. Known limitations

- The MS-MARCO cross-encoder is trained on web prose; it is weaker on spreadsheet rows and slide fragments.
  The title/section header mitigates this; table-specific rerankers would do better.
- Faithfulness and support checks are lexical/embedding-based heuristics, not entailment models.
- Experiments vary retrieval and generation parameters at query time. Chunking and embedding-model changes require
  re-indexing the knowledge base; the run snapshot records which chunking/embedding produced each result.
- Sparse retrieval is Postgres full-text search (`english` configuration), not BM25, and is English-centric; the
  multilingual embedding model is available for dense retrieval.
- OCR requires Tesseract on the worker (installed in the Docker image; optional locally).
