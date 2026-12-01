"""Advanced retrieval pipeline.

question → classification → query planning (condense / rewrite / multi-query / decomposition)
→ per query: dense (pgvector HNSW, cosine) + sparse (Postgres FTS, ts_rank_cd) with SQL metadata filters
→ weighted Reciprocal Rank Fusion → cross-encoder rerank (max over original + sub-questions)
→ MMR diversity → sub-question coverage → context quality check → bounded adaptive second round
→ context selection (token budget, dedupe, parent expansion) → numbered sources S1..Sn

Every stage is recorded for the Retrieval Inspector.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Session

from app.ai.config import RetrievalConfig, SearchFilters
from app.ai.embeddings.providers import get_embedder
from app.ai.providers.llm import BaseLLM, LLMError, parse_json_object
from app.ai.reranking.reranker import CrossEncoderReranker, get_reranker
from app.ai.text import content_terms, estimate_tokens, truncate, words
from app.models import KnowledgeBase, RetrievalExecution, RetrievalResult

log = logging.getLogger("documind.retrieval")

ALLOWED_DIMS = {384, 768, 1024, 1536}


# ----------------------------------------------------------------------------- data classes
@dataclass
class Candidate:
    chunk_id: uuid.UUID
    document_id: uuid.UUID = None  # type: ignore[assignment]
    knowledge_base_id: uuid.UUID = None  # type: ignore[assignment]
    content: str = ""
    section: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    kind: str = "standalone"
    parent_id: uuid.UUID | None = None
    source_type: str = "text"
    metadata: dict = field(default_factory=dict)
    content_hash: str = ""
    title: str = ""
    file_name: str = ""
    file_type: str = ""
    dense: dict[str, float] = field(default_factory=dict)  # query label -> cosine
    sparse: dict[str, float] = field(default_factory=dict)  # query label -> ts_rank
    rrf: float = 0.0
    rerank: float | None = None
    rerank_by: str | None = None
    mmr_rank: int | None = None
    relevance: float = 0.0


@dataclass
class Source:
    marker: int
    chunk_id: str
    document_id: str
    knowledge_base_id: str
    title: str
    file_name: str
    file_type: str
    page: int | None
    page_end: int | None
    section: str | None
    content: str
    parent_content: str | None
    relevance: float
    source_type: str
    injection_flags: list[str]
    scores: dict[str, Any]

    @property
    def location(self) -> str:
        parts = []
        if self.page:
            unit = {"pptx": "slide", "xlsx": "sheet"}.get(self.file_type, "page")
            parts.append(
                f"{unit} {self.page}"
                + (f"–{self.page_end}" if self.page_end and self.page_end != self.page else "")
            )
        if self.section:
            parts.append(f"section “{truncate(self.section, 80)}”")
        return ", ".join(parts) or "document"


@dataclass
class RetrievalOutcome:
    query: str
    standalone_query: str
    sources: list[Source]
    stages: dict[str, Any]
    timings: dict[str, int]
    evidence_level: str
    execution_id: uuid.UUID | None = None
    context_tokens: int = 0
    candidates: list[Candidate] = field(default_factory=list)


# ----------------------------------------------------------------------------- classification
_COMPARE = re.compile(
    r"\b(compare|comparison|versus|vs\.?|differ|difference|differences|changed|change between|contrast|similarities)\b",
    re.I,
)
_SUMMARY = re.compile(r"\b(summar\w*|overview|tl;?dr|key points|main points|gist)\b", re.I)
_LIST = re.compile(r"^\s*(list|enumerate|what are (all|the)|which)\b", re.I)
_PROC = re.compile(r"^\s*(how (do|can|to|should)|steps|procedure)\b", re.I)
_YESNO = re.compile(r"^\s*(is|are|does|do|did|can|will|has|have|was|were|should)\b", re.I)
_PRONOUN = re.compile(r"\b(it|its|they|them|their|this|that|these|those|he|she|the same|above)\b", re.I)


def classify_question(q: str) -> dict[str, Any]:
    if _COMPARE.search(q):
        kind = "comparison"
    elif _SUMMARY.search(q):
        kind = "summary"
    elif _LIST.search(q):
        kind = "list"
    elif _PROC.search(q):
        kind = "procedural"
    elif _YESNO.search(q):
        kind = "yes_no"
    else:
        kind = "factual"
    n_words = len(q.split())
    multi = q.count("?") > 1 or (kind == "comparison" and len(re.findall(r",| and ", q)) >= 1)
    return {"type": kind, "complex": multi or n_words > 28, "words": n_words}


# ----------------------------------------------------------------------------- query planning
PLANNER_PROMPT = """You prepare search queries for a document retrieval system. Return ONLY a JSON object:
{{"standalone": str, "rewrite": str, "variants": [str], "sub_questions": [str]}}
- "standalone": the user's latest question rewritten to be fully self-contained using the chat history
  (resolve pronouns/references). Same meaning, no new facts.
- "rewrite": a concise keyword-rich search query for the standalone question.
- "variants": up to {n_variants} alternative phrasings (synonyms, expanded acronyms). [] if not useful.
- "sub_questions": if the question needs several separate facts (comparisons, multi-part), up to 4 focused
  sub-questions, each answerable from one passage. Otherwise [].
Chat history (most recent last):
{history}
Latest question: {question}"""


def plan_queries(
    question: str, history: list[dict], cfg: RetrievalConfig, cls: dict, llm: BaseLLM | None
) -> dict:
    plan: dict[str, Any] = {
        "standalone": question,
        "rewrite": None,
        "variants": [],
        "sub_questions": [],
        "planner": "none",
    }
    if llm is not None and (cfg.query_rewrite or cfg.multi_query or cfg.query_decomposition or history):
        hist = "\n".join(f"{m['role']}: {truncate(m['content'], 300)}" for m in history[-6:]) or "(none)"
        try:
            r = llm.complete(
                [
                    {
                        "role": "user",
                        "content": PLANNER_PROMPT.format(
                            history=hist,
                            question=question,
                            n_variants=cfg.max_query_variants if cfg.multi_query else 0,
                        ),
                    }
                ],
                temperature=0.0,
                max_tokens=400,
                json_mode=True,
            )
            data = parse_json_object(r.text)
            plan["planner"] = f"llm:{llm.model}"
            sa = str(data.get("standalone") or "").strip()
            if sa and len(sa) < 600:
                plan["standalone"] = sa
            if cfg.query_rewrite:
                rw = str(data.get("rewrite") or "").strip()
                plan["rewrite"] = (
                    rw if rw and rw.lower() != plan["standalone"].lower() and len(rw) < 400 else None
                )
            if cfg.multi_query:
                plan["variants"] = [str(v).strip() for v in (data.get("variants") or []) if str(v).strip()][
                    : cfg.max_query_variants
                ]
            if cfg.query_decomposition and (cls["complex"] or cls["type"] in ("comparison", "list")):
                plan["sub_questions"] = [
                    str(v).strip() for v in (data.get("sub_questions") or []) if str(v).strip()
                ][:4]
        except (LLMError, ValueError, TypeError) as e:
            plan["planner_error"] = truncate(str(e), 200)
    elif history and _PRONOUN.search(question) and len(question.split()) < 14:
        # Deterministic follow-up handling: carry over key terms of the previous user turn.
        prev = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
        extra = [w for w in words(prev) if w not in set(words(question)) and len(w) > 3][:8]
        if extra:
            plan["standalone"] = f"{question} ({' '.join(extra)})"
            plan["planner"] = "heuristic:followup"
    if cfg.query_decomposition and not plan["sub_questions"] and question.count("?") > 1:
        plan["sub_questions"] = [s.strip() + "?" for s in question.split("?") if len(s.strip().split()) >= 3][
            :4
        ]
        plan["planner"] = plan["planner"] + "+split" if plan["planner"] != "none" else "heuristic:split"
    return plan


# ----------------------------------------------------------------------------- SQL retrieval
def _filter_sql(f: SearchFilters, doc_ids: list[uuid.UUID]) -> tuple[str, dict]:
    clauses, params = [], {}
    ids = list(doc_ids) + [uuid.UUID(d) for d in f.document_ids]
    if ids:
        clauses.append("c.document_id = ANY(:f_doc_ids)")
        params["f_doc_ids"] = ids
    if f.file_types:
        clauses.append("d.file_type = ANY(:f_types)")
        params["f_types"] = [t.lower() for t in f.file_types]
    if f.date_from:
        clauses.append("d.created_at >= CAST(:f_from AS timestamptz)")
        params["f_from"] = f.date_from
    if f.date_to:
        clauses.append("d.created_at < CAST(:f_to AS timestamptz) + interval '1 day'")
        params["f_to"] = f.date_to
    if f.section_contains:
        clauses.append("c.section ILIKE :f_sec ESCAPE '\\'")
        params["f_sec"] = "%" + re.sub(r"([%_\\])", r"\\\1", f.section_contains) + "%"
    if f.page_from:
        clauses.append("c.page_end >= :f_pf")
        params["f_pf"] = f.page_from
    if f.page_to:
        clauses.append("c.page_start <= :f_pt")
        params["f_pt"] = f.page_to
    if f.tags:
        clauses.append("d.tags @> CAST(:f_tags AS jsonb)")
        import json

        params["f_tags"] = json.dumps(f.tags)
    return (" AND " + " AND ".join(clauses)) if clauses else "", params


def _typed(stmt, params: dict):
    types = {"kbs": ARRAY(UUID(as_uuid=True)), "f_doc_ids": ARRAY(UUID(as_uuid=True))}
    return stmt.bindparams(*[bindparam(k, type_=t) for k, t in types.items() if k in params])


def dense_search(
    db: Session,
    ws: uuid.UUID,
    kbs: list[uuid.UUID],
    model: str,
    dim: int,
    qvec: list[float],
    k: int,
    fsql: str,
    fparams: dict,
) -> list[tuple[uuid.UUID, float]]:
    if dim not in ALLOWED_DIMS:
        raise ValueError(f"Unsupported embedding dimension {dim}")
    vec = "[" + ",".join(f"{x:.6f}" for x in qvec) + "]"
    sql = text(f"""
        SELECT ce.chunk_id, 1 - (ce.embedding::vector({dim}) <=> CAST(:qv AS vector({dim}))) AS score
        FROM chunk_embeddings ce
        JOIN chunks c ON c.id = ce.chunk_id
        JOIN documents d ON d.id = c.document_id
        WHERE ce.dim = {dim} AND ce.model = :model AND ce.knowledge_base_id = ANY(:kbs)
          AND c.workspace_id = :ws AND c.is_retrievable {fsql}
        ORDER BY ce.embedding::vector({dim}) <=> CAST(:qv AS vector({dim}))
        LIMIT :k""")
    params = {"qv": vec, "model": model, "kbs": kbs, "ws": ws, "k": k, **fparams}
    db.execute(text("SET LOCAL hnsw.ef_search = 100"))
    db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    return [(r[0], float(r[1])) for r in db.execute(_typed(sql, params), params)]


def _or_tsquery(q: str) -> str | None:
    terms = [t for t in dict.fromkeys(re.findall(r"[A-Za-z0-9]+", q.lower())) if len(t) > 1][:32]
    return " | ".join(terms) if terms else None


def sparse_search(
    db: Session, ws: uuid.UUID, kbs: list[uuid.UUID], query: str, k: int, fsql: str, fparams: dict
) -> list[tuple[uuid.UUID, float]]:
    tsq = _or_tsquery(query)
    if not tsq:
        return []
    sql = text(f"""
        WITH q AS (SELECT to_tsquery('english', :tsq) AS query)
        SELECT c.id, ts_rank_cd(c.tsv, q.query, 32) AS score
        FROM chunks c JOIN documents d ON d.id = c.document_id, q
        WHERE c.knowledge_base_id = ANY(:kbs) AND c.workspace_id = :ws AND c.is_retrievable
          AND c.tsv @@ q.query {fsql}
        ORDER BY score DESC, c.chunk_index
        LIMIT :k""")
    params = {"tsq": tsq, "kbs": kbs, "ws": ws, "k": k, **fparams}
    return [(r[0], float(r[1])) for r in db.execute(_typed(sql, params), params)]


def hydrate(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, Candidate]:
    if not ids:
        return {}
    sql = text("""
        SELECT c.id, c.document_id, c.knowledge_base_id, c.content, c.section, c.page_start, c.page_end, c.kind,
               c.parent_id, c.source_type, c.chunk_metadata, c.content_hash, d.title, d.file_name, d.file_type
        FROM chunks c JOIN documents d ON d.id = c.document_id WHERE c.id = ANY(:ids)""").bindparams(
        bindparam("ids", type_=ARRAY(UUID(as_uuid=True)))
    )
    out = {}
    for r in db.execute(sql, {"ids": ids}):
        out[r[0]] = Candidate(
            chunk_id=r[0],
            document_id=r[1],
            knowledge_base_id=r[2],
            content=r[3],
            section=r[4],
            page_start=r[5],
            page_end=r[6],
            kind=r[7],
            parent_id=r[8],
            source_type=r[9],
            metadata=r[10] or {},
            content_hash=r[11],
            title=r[12],
            file_name=r[13],
            file_type=r[14],
        )
    return out


def _embeddings(db: Session, ids: list[uuid.UUID], model: str) -> dict[uuid.UUID, np.ndarray]:
    if not ids:
        return {}
    sql = text(
        "SELECT chunk_id, embedding FROM chunk_embeddings WHERE chunk_id = ANY(:ids) AND model = :m"
    ).bindparams(bindparam("ids", type_=ARRAY(UUID(as_uuid=True))))
    out = {}
    for cid, v in db.execute(sql, {"ids": ids, "m": model}):
        out[cid] = np.asarray(v.to_numpy() if hasattr(v, "to_numpy") else v, dtype=np.float32)
    return out


# ----------------------------------------------------------------------------- algorithms
def rrf_fuse(rankings: list[tuple[str, float, list[uuid.UUID]]], k: int) -> dict[uuid.UUID, float]:
    """Weighted Reciprocal Rank Fusion: score(d) = Σ_lists w / (k + rank(d))."""
    scores: dict[uuid.UUID, float] = defaultdict(float)
    for _, weight, ids in rankings:
        for rank, cid in enumerate(ids, start=1):
            scores[cid] += weight / (k + rank)
    return dict(scores)


def mmr(cands: list[Candidate], vecs: dict[uuid.UUID, np.ndarray], lam: float, n: int) -> list[Candidate]:
    """Maximal Marginal Relevance over relevance scores and chunk-chunk cosine similarity."""
    pool = list(cands)
    chosen: list[Candidate] = []
    norm = {cid: v / (np.linalg.norm(v) + 1e-9) for cid, v in vecs.items()}
    while pool and len(chosen) < n:
        best, best_score = None, -1e9
        for c in pool:
            sim = 0.0
            if chosen and c.chunk_id in norm:
                sims = [float(norm[c.chunk_id] @ norm[s.chunk_id]) for s in chosen if s.chunk_id in norm]
                if c.content_hash in {s.content_hash for s in chosen}:
                    sims.append(1.0)
                sim = max(sims) if sims else 0.0
            score = lam * c.relevance - (1 - lam) * sim
            if score > best_score:
                best, best_score = c, score
        chosen.append(best)
        pool.remove(best)
    return chosen


def evidence_level(sources: list[Source], min_rel: float) -> str:
    """Deterministic rubric (documented in docs/RAG.md). Not an LLM self-assessment."""
    strong = [s for s in sources if s.relevance >= max(0.6, min_rel)]
    ok = [s for s in sources if s.relevance >= min_rel]
    if len(strong) >= 2 or (len(strong) == 1 and len(ok) >= 2):
        return "strong"
    if strong or len(ok) >= 2:
        return "moderate"
    if ok:
        return "weak"
    return "insufficient"


# ----------------------------------------------------------------------------- main entry
class RetrievalEngine:
    def __init__(
        self,
        db: Session,
        workspace_id: uuid.UUID,
        kb_ids: list[uuid.UUID],
        cfg: RetrievalConfig,
        filters: SearchFilters | None = None,
        doc_ids: list[uuid.UUID] | None = None,
        llm: BaseLLM | None = None,
    ) -> None:
        self.db, self.ws, self.kb_ids, self.cfg = db, workspace_id, kb_ids, cfg
        self.filters = filters or SearchFilters()
        self.doc_ids = doc_ids or []
        self.llm = llm
        kbs = list(db.scalars(select(KnowledgeBase).where(KnowledgeBase.id.in_(kb_ids)))) if kb_ids else []
        groups: dict[tuple[str, str, int], list[uuid.UUID]] = defaultdict(list)
        for kb in kbs:
            groups[(kb.embedding_provider, kb.embedding_model, kb.embedding_dim)].append(kb.id)
        self.groups = dict(groups)

    def retrieve(
        self,
        question: str,
        *,
        history: list[dict] | None = None,
        user_id: uuid.UUID | None = None,
        source: str = "chat",
        record: bool = True,
        extra_stages: dict | None = None,
    ) -> RetrievalOutcome:
        t_all = time.perf_counter()
        timings: dict[str, int] = {}
        stages: dict[str, Any] = {}
        cfg = self.cfg
        history = history or []

        t = time.perf_counter()
        cls = classify_question(question)
        stages["classification"] = cls
        plan = plan_queries(question, history, cfg, cls, self.llm)
        stages["query_plan"] = plan
        timings["query_planning_ms"] = _ms(t)

        fsql, fparams = _filter_sql(self.filters, self.doc_ids)
        stages["filters"] = {
            "workspace_id": str(self.ws),
            "knowledge_base_ids": [str(k) for k in self.kb_ids],
            **self.filters.model_dump(exclude_defaults=True),
            **({"document_ids": [str(d) for d in self.doc_ids]} if self.doc_ids else {}),
        }

        queries = self._query_list(plan)
        cands, lists, retrieval_trace = self._first_stage(queries, fsql, fparams, timings)
        stages["retrieval"] = retrieval_trace

        ranked, rerank_info = self._rank(plan, cands, lists, timings)
        stages["fusion"] = {
            "method": "weighted_rrf" if cfg.method == "hybrid" else cfg.method,
            "rrf_k": cfg.rrf_k,
            "weights": {"dense": cfg.dense_weight, "sparse": cfg.sparse_weight},
            "candidates": len(cands),
        }
        stages["rerank"] = rerank_info

        # Context quality check + bounded adaptive retrieval
        ok = [c for c in ranked if c.relevance >= cfg.min_relevance]
        rounds = [
            {
                "round": 1,
                "relevant_candidates": len(ok),
                "top_relevance": round(ranked[0].relevance, 4) if ranked else 0,
            }
        ]
        if cfg.adaptive_retrieval and len(ok) < 2 and cfg.max_retrieval_rounds > 1:
            t = time.perf_counter()
            extra_q = self._fallback_queries(plan)
            more_cands, more_lists, trace2 = self._first_stage(extra_q, fsql, fparams, timings, k_mult=2)
            for cid, c in more_cands.items():
                if cid in cands:
                    cands[cid].dense.update(c.dense)
                    cands[cid].sparse.update(c.sparse)
                else:
                    cands[cid] = c
            lists.extend(more_lists)
            ranked, rerank_info = self._rank(plan, cands, lists, timings)
            stages["rerank"] = rerank_info
            ok = [c for c in ranked if c.relevance >= cfg.min_relevance]
            rounds.append(
                {
                    "round": 2,
                    "queries": extra_q,
                    "relevant_candidates": len(ok),
                    "top_relevance": round(ranked[0].relevance, 4) if ranked else 0,
                    "retrieval": trace2,
                    "ms": _ms(t),
                }
            )
        stages["quality_check"] = {"min_relevance": cfg.min_relevance, "rounds": rounds}

        t = time.perf_counter()
        pool = ok if ok else ranked[:2]
        if cfg.use_mmr and len(pool) > 1:
            vecs: dict[uuid.UUID, np.ndarray] = {}
            for (_, model, _), _kbs in self.groups.items():
                vecs.update(_embeddings(self.db, [c.chunk_id for c in pool], model))
            diverse = mmr(pool, vecs, cfg.mmr_lambda, len(pool))
        else:
            diverse = list(pool)
        for i, c in enumerate(diverse, start=1):
            c.mmr_rank = i
        selected = self._ensure_subquestion_coverage(diverse, ranked, plan)
        sources, ctx_tokens = self._select_context(selected)
        timings["selection_ms"] = _ms(t)
        stages["selection"] = {
            "mmr": cfg.use_mmr,
            "mmr_lambda": cfg.mmr_lambda,
            "selected": len(sources),
            "context_tokens": ctx_tokens,
            "context_token_limit": cfg.context_token_limit,
            "parent_context": cfg.parent_context,
            "injection_flagged": sum(1 for s in sources if s.injection_flags),
        }
        level = evidence_level(sources, cfg.min_relevance)
        stages["evidence"] = {"level": level}
        if extra_stages:
            stages.update(extra_stages)
        timings["retrieval_total_ms"] = _ms(t_all)

        out = RetrievalOutcome(
            question,
            plan["standalone"],
            sources,
            stages,
            timings,
            level,
            context_tokens=ctx_tokens,
            candidates=ranked,
        )
        if record:
            out.execution_id = self._record(out, user_id, source, ranked, lists)
        return out

    # ------------------------------------------------------------------ internals
    def _query_list(self, plan: dict) -> list[tuple[str, str]]:
        qs = [("original", plan["standalone"])]
        if plan.get("rewrite"):
            qs.append(("rewrite", plan["rewrite"]))
        qs += [(f"variant_{i + 1}", v) for i, v in enumerate(plan.get("variants") or [])]
        qs += [(f"sub_{i + 1}", v) for i, v in enumerate(plan.get("sub_questions") or [])]
        seen, out = set(), []
        for label, q in qs:
            key = q.strip().lower()
            if key and key not in seen:
                seen.add(key)
                out.append((label, q))
        return out[:9]

    def _fallback_queries(self, plan: dict) -> list[tuple[str, str]]:
        if self.llm is not None:
            try:
                r = self.llm.complete(
                    [
                        {
                            "role": "user",
                            "content": "Write a short passage (2-3 sentences) that would plausibly appear in a business or technical "
                            f"document and answer this question. Output only the passage.\nQuestion: {plan['standalone']}",
                        }
                    ],
                    temperature=0.2,
                    max_tokens=160,
                )
                return [("hyde", r.text.strip()[:800])]
            except LLMError:
                pass
        terms = list(dict.fromkeys(content_terms(plan["standalone"])))
        return [("relaxed_terms", " ".join(terms))] if terms else []

    def _first_stage(self, queries, fsql, fparams, timings, k_mult: int = 1):
        cfg = self.cfg
        k = cfg.candidate_k * k_mult
        cands: dict[uuid.UUID, Candidate] = {}
        lists: list[tuple[str, float, list[uuid.UUID]]] = []
        trace: dict[str, Any] = {
            "queries": [{"label": lb, "text": q} for lb, q in queries],
            "dense": {},
            "sparse": {},
        }
        dense_ms = sparse_ms = embed_ms = 0
        for label, q in queries:
            if cfg.method in ("hybrid", "dense"):
                for (provider, model, dim), kbs in self.groups.items():
                    t = time.perf_counter()
                    qvec = get_embedder(provider, model, dim).embed_query(q)
                    embed_ms += _ms(t)
                    t = time.perf_counter()
                    hits = dense_search(self.db, self.ws, kbs, model, dim, qvec, k, fsql, fparams)
                    dense_ms += _ms(t)
                    for cid, s in hits:
                        cands.setdefault(cid, Candidate(cid)).dense[label] = s
                    lists.append((f"dense:{label}", cfg.dense_weight, [h[0] for h in hits]))
                    trace["dense"].setdefault(label, []).extend(
                        {"chunk_id": str(c), "score": round(s, 4)} for c, s in hits[:20]
                    )
            if cfg.method in ("hybrid", "sparse"):
                t = time.perf_counter()
                hits = sparse_search(self.db, self.ws, self.kb_ids, q, k, fsql, fparams)
                sparse_ms += _ms(t)
                for cid, s in hits:
                    cands.setdefault(cid, Candidate(cid)).sparse[label] = s
                lists.append((f"sparse:{label}", cfg.sparse_weight, [h[0] for h in hits]))
                trace["sparse"][label] = [{"chunk_id": str(c), "score": round(s, 4)} for c, s in hits[:20]]
        timings["embedding_ms"] = timings.get("embedding_ms", 0) + embed_ms
        timings["dense_ms"] = timings.get("dense_ms", 0) + dense_ms
        timings["sparse_ms"] = timings.get("sparse_ms", 0) + sparse_ms
        details = hydrate(self.db, list(cands))
        for cid, c in list(cands.items()):
            d = details.get(cid)
            if d is None:
                cands.pop(cid)
                continue
            d.dense, d.sparse = c.dense, c.sparse
            cands[cid] = d
        return cands, lists, trace

    def _rank(self, plan, cands, lists, timings) -> tuple[list[Candidate], dict]:
        cfg = self.cfg
        fused = rrf_fuse(lists, cfg.rrf_k)
        for cid, c in cands.items():
            c.rrf = fused.get(cid, 0.0)
        ranked = sorted(cands.values(), key=lambda c: c.rrf, reverse=True)
        info: dict[str, Any] = {"enabled": cfg.rerank}
        if not ranked:
            return ranked, info
        if cfg.rerank:
            t = time.perf_counter()
            reranker = get_reranker()
            head = ranked[: cfg.rerank_top_n]
            probes = [("original", plan["standalone"])] + [
                (f"sub_{i + 1}", s) for i, s in enumerate(plan.get("sub_questions") or [])
            ]
            best = [(-1.0, "original")] * len(head)
            # The reranker sees the same situating header as the embedder (document title + section path):
            # facts like "amended agreement" or a slide title often live only in that header.
            passages = [_rerank_text(c) for c in head]
            for label, q in probes:
                scores = reranker.score(q, passages)
                best = [(s, label) if s > b[0] else b for s, b in zip(scores, best, strict=True)]
            for c, (s, label) in zip(head, best, strict=True):
                c.rerank, c.rerank_by, c.relevance = s, label, s
            tail_floor = min((c.relevance for c in head), default=0.0)
            for c in ranked[cfg.rerank_top_n :]:
                c.relevance = min(tail_floor, 0.0)
            ranked = sorted(head, key=lambda c: c.rerank or 0, reverse=True) + ranked[cfg.rerank_top_n :]
            timings["rerank_ms"] = timings.get("rerank_ms", 0) + _ms(t)
            info.update(
                {
                    "model": reranker.name,
                    "type": "cross-encoder" if isinstance(reranker, CrossEncoderReranker) else "lexical",
                    "reranked": len(head),
                    "probes": [p[0] for p in probes],
                }
            )
        else:
            top = ranked[0].rrf or 1.0
            for c in ranked:
                c.relevance = c.rrf / top  # relative only — documented as weaker basis for evidence quality
            info["relevance_basis"] = "relative_rrf"
        return ranked, info

    def _ensure_subquestion_coverage(
        self, diverse: list[Candidate], ranked: list[Candidate], plan: dict
    ) -> list[Candidate]:
        subs = [f"sub_{i + 1}" for i in range(len(plan.get("sub_questions") or []))]
        selected = diverse[: self.cfg.top_k]
        if not subs:
            return selected
        for label in subs:
            if any(c.rerank_by == label for c in selected):
                continue  # this sub-question already has dedicated evidence
            best = next(
                (c for c in ranked if c.rerank_by == label and c.relevance >= self.cfg.min_relevance * 0.75),
                None,
            )
            if best is not None and best not in selected:
                selected.append(best)
        return selected[: self.cfg.top_k + len(subs)]

    def _select_context(self, chosen: list[Candidate]) -> tuple[list[Source], int]:
        cfg = self.cfg
        parents: dict[uuid.UUID, str] = {}
        if cfg.parent_context:
            pids = [c.parent_id for c in chosen if c.parent_id]
            if pids:
                parents = {cid: c.content for cid, c in hydrate(self.db, pids).items()}
        sources: list[Source] = []
        seen_hash: set[str] = set()
        used_parent: set[uuid.UUID] = set()
        budget = cfg.context_token_limit
        total = 0
        for c in chosen:
            if c.content_hash in seen_hash:
                continue
            parent = parents.get(c.parent_id) if c.parent_id and c.parent_id not in used_parent else None
            cost = estimate_tokens(c.content) + (estimate_tokens(parent) if parent else 0)
            if total + cost > budget:
                if parent and total + estimate_tokens(c.content) <= budget:
                    parent, cost = None, estimate_tokens(c.content)
                elif sources:
                    continue
            seen_hash.add(c.content_hash)
            if parent and c.parent_id:
                used_parent.add(c.parent_id)
            total += cost
            sources.append(
                Source(
                    marker=len(sources) + 1,
                    chunk_id=str(c.chunk_id),
                    document_id=str(c.document_id),
                    knowledge_base_id=str(c.knowledge_base_id),
                    title=c.title,
                    file_name=c.file_name,
                    file_type=c.file_type,
                    page=c.page_start,
                    page_end=c.page_end,
                    section=c.section,
                    content=c.content,
                    parent_content=parent,
                    relevance=round(c.relevance, 4),
                    source_type=c.source_type,
                    injection_flags=list(c.metadata.get("injection_flags") or []),
                    scores={
                        "dense": {k: round(v, 4) for k, v in c.dense.items()},
                        "sparse": {k: round(v, 4) for k, v in c.sparse.items()},
                        "rrf": round(c.rrf, 5),
                        "rerank": round(c.rerank, 4) if c.rerank is not None else None,
                        "rerank_by": c.rerank_by,
                        "mmr_rank": c.mmr_rank,
                    },
                )
            )
        return sources, total

    def _record(self, out: RetrievalOutcome, user_id, source, ranked, lists) -> uuid.UUID:
        ex = RetrievalExecution(
            workspace_id=self.ws,
            user_id=user_id,
            source=source,
            query=out.query,
            knowledge_base_ids=self.kb_ids,
            config=self.cfg.model_dump(),
            stages=out.stages,
            timings=out.timings,
            context_token_count=out.context_tokens,
        )
        self.db.add(ex)
        self.db.flush()
        snap = {c.chunk_id: c for c in ranked}

        def snapshot(c: Candidate | None) -> dict:
            if c is None:
                return {}
            return {
                "title": c.title,
                "file_name": c.file_name,
                "page": c.page_start,
                "section": c.section,
                "excerpt": truncate(c.content, 320),
                "document_id": str(c.document_id),
                "kind": c.kind,
            }

        rows = []
        for name, _, ids in lists:
            stage, label = name.split(":", 1)
            for rank, cid in enumerate(ids[:15], start=1):
                c = snap.get(cid)
                score = (c.dense.get(label) if stage == "dense" else c.sparse.get(label)) if c else None
                rows.append(
                    RetrievalResult(
                        execution_id=ex.id,
                        chunk_id=cid,
                        stage=stage,
                        query_label=label,
                        rank=rank,
                        score=score,
                        snapshot=snapshot(c),
                    )
                )
        for rank, c in enumerate(sorted(ranked, key=lambda c: c.rrf, reverse=True)[:25], start=1):
            rows.append(
                RetrievalResult(
                    execution_id=ex.id,
                    chunk_id=c.chunk_id,
                    stage="hybrid",
                    rank=rank,
                    score=c.rrf,
                    snapshot=snapshot(c),
                )
            )
        for rank, c in enumerate([c for c in ranked if c.rerank is not None][:25], start=1):
            rows.append(
                RetrievalResult(
                    execution_id=ex.id,
                    chunk_id=c.chunk_id,
                    stage="rerank",
                    rank=rank,
                    score=c.rerank,
                    query_label=c.rerank_by,
                    snapshot=snapshot(c),
                )
            )
        for s in out.sources:
            rows.append(
                RetrievalResult(
                    execution_id=ex.id,
                    chunk_id=uuid.UUID(s.chunk_id),
                    stage="selected",
                    rank=s.marker,
                    score=s.relevance,
                    snapshot=snapshot(snap.get(uuid.UUID(s.chunk_id))),
                )
            )
        self.db.add_all(rows)
        self.db.flush()
        return ex.id


def _rerank_text(c: Candidate) -> str:
    head = c.title + (f" — {c.section}" if c.section else "")
    return f"{head}\n{c.content}"[:2000]


def _ms(t: float) -> int:
    return int((time.perf_counter() - t) * 1000)


def sources_payload(sources: list[Source]) -> list[dict]:
    out = []
    for s in sources:
        d = asdict(s)
        d.pop("parent_content", None)
        d["excerpt"] = truncate(d.pop("content"), 700)
        d["location"] = s.location
        out.append(d)
    return out
