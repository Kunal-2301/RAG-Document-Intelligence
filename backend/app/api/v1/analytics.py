"""Analytics computed from real database records only (no sampled or synthetic numbers)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import CurrentUser, get_current_user
from app.services import access

router = APIRouter(prefix="/analytics", tags=["analytics"])


def _rows(db: Session, sql: str, **p) -> list[dict]:
    return [dict(r._mapping) for r in db.execute(text(sql), p)]


@router.get("/overview")
def overview(
    workspace_id: uuid.UUID,
    days: int = Query(30, ge=1, le=365),
    knowledge_base_id: uuid.UUID | None = None,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.require_role(db, cu, workspace_id, access.READ)
    p = {"ws": workspace_id, "days": days, "kb": knowledge_base_id}
    kb_filter = "AND (CAST(:kb AS uuid) IS NULL OR d.knowledge_base_id = CAST(:kb AS uuid))"
    totals = _rows(
        db,
        f"""
        SELECT count(*) AS documents,
               count(*) FILTER (WHERE status='completed') AS processed,
               count(*) FILTER (WHERE status='failed') AS failed,
               count(*) FILTER (WHERE status IN ('queued','uploading','processing','extracting','chunking','embedding','indexing')) AS processing,
               coalesce(sum(page_count),0) AS pages, coalesce(sum(chunk_count),0) AS chunks,
               coalesce(sum(size_bytes),0) AS storage_bytes,
               avg(processing_ms) FILTER (WHERE status='completed') AS avg_processing_ms,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY processing_ms) FILTER (WHERE status='completed') AS p95_processing_ms
        FROM documents d WHERE d.workspace_id = :ws {kb_filter}""",
        **p,
    )[0]
    done = (totals["processed"] or 0) + (totals["failed"] or 0)
    totals["ingestion_success_rate"] = round(totals["processed"] / done, 4) if done else None
    for k in ("avg_processing_ms", "p95_processing_ms"):
        totals[k] = round(float(totals[k]), 1) if totals[k] is not None else None
    by_type = _rows(
        db,
        f"SELECT file_type, count(*) AS count, coalesce(sum(size_bytes),0) AS bytes FROM documents d "
        f"WHERE d.workspace_id=:ws {kb_filter} GROUP BY file_type ORDER BY count DESC",
        **p,
    )
    by_status = _rows(
        db,
        f"SELECT status, count(*) AS count FROM documents d WHERE d.workspace_id=:ws {kb_filter} "
        "GROUP BY status ORDER BY count DESC",
        **p,
    )
    uploads = _rows(
        db,
        f"""
        SELECT to_char(day, 'YYYY-MM-DD') AS day, coalesce(c.count,0) AS uploads, coalesce(c.failed,0) AS failed
        FROM generate_series(date_trunc('day', now()) - make_interval(days => :days - 1), date_trunc('day', now()), '1 day') day
        LEFT JOIN (SELECT date_trunc('day', created_at) AS d, count(*) AS count, count(*) FILTER (WHERE status='failed') AS failed
                   FROM documents d WHERE d.workspace_id=:ws {kb_filter} GROUP BY 1) c ON c.d = day
        ORDER BY day""",
        **p,
    )
    latency = _rows(
        db,
        f"""
        SELECT to_char(date_trunc('day', processed_at), 'YYYY-MM-DD') AS day, round(avg(processing_ms)) AS avg_ms,
               round(CAST(percentile_cont(0.95) WITHIN GROUP (ORDER BY processing_ms) AS numeric)) AS p95_ms, count(*) AS n
        FROM documents d WHERE d.workspace_id=:ws AND processed_at > now() - make_interval(days => :days) {kb_filter}
        GROUP BY 1 ORDER BY 1""",
        **p,
    )
    stage_avgs = _rows(
        db,
        """
        SELECT key AS stage, round(avg(CAST(value AS numeric))) AS avg_ms
        FROM processing_jobs j, jsonb_each_text(j.stage_timings)
        WHERE j.workspace_id=:ws AND j.status='completed' AND j.created_at > now() - make_interval(days => :days)
        GROUP BY key ORDER BY avg_ms DESC""",
        **p,
    )
    kb_sizes = _rows(
        db,
        """
        SELECT k.id::text AS id, k.name, k.status, count(d.id) AS documents, coalesce(sum(d.chunk_count),0) AS chunks,
               coalesce(sum(d.size_bytes),0) AS bytes
        FROM knowledge_bases k LEFT JOIN documents d ON d.knowledge_base_id = k.id
        WHERE k.workspace_id=:ws GROUP BY k.id ORDER BY chunks DESC""",
        **p,
    )
    queries = _rows(
        db,
        """
        SELECT to_char(date_trunc('day', created_at), 'YYYY-MM-DD') AS day, count(*) AS queries,
               round(avg(CAST(timings->>'retrieval_total_ms' AS numeric))) AS avg_retrieval_ms
        FROM retrieval_executions WHERE workspace_id=:ws AND created_at > now() - make_interval(days => :days)
        GROUP BY 1 ORDER BY 1""",
        **p,
    )
    usage = _rows(
        db,
        """
        SELECT kind, provider, model, count(*) AS calls, sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,
               sum(cost_usd) AS cost_usd, round(avg(latency_ms)) AS avg_latency_ms,
               count(*) FILTER (WHERE NOT success) AS errors
        FROM usage_records WHERE workspace_id=:ws AND created_at > now() - make_interval(days => :days)
        GROUP BY kind, provider, model ORDER BY calls DESC""",
        **p,
    )
    evidence = _rows(
        db,
        """
        SELECT m.evidence_quality AS level, count(*) AS count FROM messages m JOIN conversations c ON c.id = m.conversation_id
        WHERE c.workspace_id=:ws AND m.role='assistant' AND m.evidence_quality IS NOT NULL
          AND m.created_at > now() - make_interval(days => :days) GROUP BY 1""",
        **p,
    )
    failures = _rows(
        db,
        f"""
        SELECT d.id::text AS id, d.title, d.file_name, d.error, d.updated_at FROM documents d
        WHERE d.workspace_id=:ws AND d.status='failed' {kb_filter} ORDER BY d.updated_at DESC LIMIT 10""",
        **p,
    )
    return {
        "totals": totals,
        "by_type": by_type,
        "by_status": by_status,
        "uploads_over_time": uploads,
        "processing_latency": latency,
        "stage_latency": stage_avgs,
        "knowledge_bases": kb_sizes,
        "queries_over_time": queries,
        "usage": usage,
        "evidence_quality": evidence,
        "recent_failures": failures,
        "days": days,
    }


@router.get("/dashboard")
def dashboard(
    workspace_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    access.require_role(db, cu, workspace_id, access.READ)
    p = {"ws": workspace_id, "uid": cu.id}
    return {
        "recent_documents": _rows(
            db,
            """SELECT d.id::text AS id, d.title, d.file_type, d.status, d.created_at, k.name AS knowledge_base
            FROM documents d JOIN knowledge_bases k ON k.id=d.knowledge_base_id WHERE d.workspace_id=:ws
            ORDER BY d.created_at DESC LIMIT 6""",
            **p,
        ),
        "recent_conversations": _rows(
            db,
            """SELECT c.id::text AS id, c.title, c.updated_at,
            (SELECT count(*) FROM messages m WHERE m.conversation_id=c.id) AS messages
            FROM conversations c WHERE c.workspace_id=:ws AND c.user_id=:uid ORDER BY c.updated_at DESC LIMIT 6""",
            **p,
        ),
        "counts": _rows(
            db,
            """SELECT
            (SELECT count(*) FROM knowledge_bases WHERE workspace_id=:ws AND status='active') AS knowledge_bases,
            (SELECT count(*) FROM documents WHERE workspace_id=:ws) AS documents,
            (SELECT count(*) FROM documents WHERE workspace_id=:ws AND status NOT IN ('completed','failed','cancelled')) AS processing,
            (SELECT count(*) FROM documents WHERE workspace_id=:ws AND status='failed') AS failed,
            (SELECT coalesce(sum(chunk_count),0) FROM documents WHERE workspace_id=:ws) AS chunks,
            (SELECT count(*) FROM conversations WHERE workspace_id=:ws AND user_id=:uid) AS conversations,
            (SELECT count(*) FROM reports WHERE workspace_id=:ws) AS reports,
            (SELECT count(*) FROM evaluation_runs WHERE workspace_id=:ws) AS evaluation_runs""",
            **p,
        )[0],
    }
