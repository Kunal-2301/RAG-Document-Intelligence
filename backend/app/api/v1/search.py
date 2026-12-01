"""Knowledge-base search and the Retrieval Inspector / retrieval test bench."""

from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.config import RetrievalConfig
from app.ai.retrieval.engine import RetrievalEngine, sources_payload
from app.ai.text import content_terms, words
from app.core.db import get_db
from app.core.deps import CurrentUser, get_current_user
from app.core.redis import rate_limit
from app.models import Message, RetrievalExecution, RetrievalResult
from app.schemas.chat import RetrievalTestIn, SearchIn
from app.services import access

router = APIRouter(tags=["search"])


def _highlights(query: str, text_: str) -> list[list[int]]:
    """Character spans in text_ whose word stems match query terms (for UI highlighting)."""
    q = set(content_terms(query))
    spans = []
    for m in re.finditer(r"[A-Za-z0-9][A-Za-z0-9\-\.%$']*[A-Za-z0-9%]|[A-Za-z0-9]", text_):
        tok = m.group(0)
        terms = content_terms(tok)
        if terms and terms[0] in q:
            spans.append([m.start(), m.end()])
    return spans[:200]


@router.post("/search")
def search(body: SearchIn, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    rate_limit(f"search:{cu.id}", 60)
    kb_ids, doc_ids = access.resolve_scope(
        db, cu, body.workspace_id, body.knowledge_base_ids, [uuid.UUID(d) for d in body.filters.document_ids]
    )
    cfg = RetrievalConfig(
        method=body.method,
        rerank=body.rerank,
        top_k=body.top_k,
        query_rewrite=False,
        query_decomposition=False,
        multi_query=False,
        use_mmr=False,
        adaptive_retrieval=False,
        parent_context=False,
        min_relevance=0.0,
        candidate_k=max(30, body.top_k * 3),
        context_token_limit=32000,
    )
    filters = body.filters.model_copy(update={"document_ids": []})
    engine = RetrievalEngine(db, body.workspace_id, kb_ids, cfg, filters, doc_ids, llm=None)
    out = engine.retrieve(body.query, user_id=cu.id, source="search")
    db.commit()
    results = []
    for s in sources_payload(out.sources):
        s["highlights"] = _highlights(body.query, s["excerpt"])
        s["search_method"] = body.method + ("+rerank" if body.rerank else "")
        results.append(s)
    return {
        "query": body.query,
        "execution_id": str(out.execution_id),
        "results": results,
        "timings": out.timings,
        "total_candidates": out.stages.get("fusion", {}).get("candidates", 0),
        "terms": list(dict.fromkeys(words(body.query))),
    }


@router.post("/retrieval/test")
def retrieval_test(
    body: RetrievalTestIn, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    """Run the full retrieval pipeline (no generation) with an explicit config — used by the inspector."""
    rate_limit(f"rtest:{cu.id}", 30)
    from app.ai.providers.llm import get_llm

    kb_ids, doc_ids = access.resolve_scope(
        db, cu, body.workspace_id, body.knowledge_base_ids, body.document_ids
    )
    engine = RetrievalEngine(
        db, body.workspace_id, kb_ids, body.retrieval, body.filters, doc_ids, llm=get_llm()
    )
    out = engine.retrieve(body.query, user_id=cu.id, source="inspector")
    db.commit()
    return {
        "execution_id": str(out.execution_id),
        "evidence_level": out.evidence_level,
        "sources": sources_payload(out.sources),
        "stages": out.stages,
        "timings": out.timings,
    }


@router.get("/retrieval/executions")
def list_executions(
    workspace_id: uuid.UUID,
    source: str | None = Query(None, max_length=20),
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.require_role(db, cu, workspace_id, access.READ)
    stmt = select(RetrievalExecution).where(RetrievalExecution.workspace_id == workspace_id)
    if source:
        stmt = stmt.where(RetrievalExecution.source == source)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(RetrievalExecution.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [
            {
                "id": str(r.id),
                "query": r.query,
                "source": r.source,
                "model": r.model,
                "created_at": r.created_at.isoformat(),
                "evidence_level": (r.stages.get("evidence") or {}).get("level"),
                "total_ms": r.timings.get("total_ms") or r.timings.get("retrieval_total_ms"),
                "selected": (r.stages.get("selection") or {}).get("selected"),
            }
            for r in rows
        ],
    }


@router.get("/retrieval/executions/{exec_id}")
def get_execution(
    exec_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    ex = access.get_execution(db, cu, exec_id)
    results = db.scalars(
        select(RetrievalResult)
        .where(RetrievalResult.execution_id == ex.id)
        .order_by(RetrievalResult.stage, RetrievalResult.query_label, RetrievalResult.rank)
    ).all()
    by_stage: dict[str, list] = {}
    for r in results:
        by_stage.setdefault(r.stage, []).append(
            {
                "chunk_id": str(r.chunk_id) if r.chunk_id else None,
                "rank": r.rank,
                "score": r.score,
                "query_label": r.query_label,
                **(r.snapshot or {}),
            }
        )
    msg = db.scalar(select(Message).where(Message.retrieval_execution_id == ex.id))
    return {
        "id": str(ex.id),
        "query": ex.query,
        "source": ex.source,
        "config": ex.config,
        "stages": ex.stages,
        "timings": ex.timings,
        "context_token_count": ex.context_token_count,
        "model": ex.model,
        "knowledge_base_ids": [str(k) for k in ex.knowledge_base_ids],
        "created_at": ex.created_at.isoformat(),
        "results": by_stage,
        "answer": {
            "id": str(msg.id),
            "content": msg.content,
            "evidence_quality": msg.evidence_quality,
            "conversation_id": str(msg.conversation_id),
        }
        if msg
        else None,
    }
