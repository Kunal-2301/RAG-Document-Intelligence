"""Document intelligence & agent workflows: research, analysis, summary, comparison, extraction, timeline."""

from __future__ import annotations

import json
import time
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.agents.workflows import EXTRACTION_TEMPLATES
from app.core.db import SessionLocal, get_db
from app.core.deps import CurrentUser, get_current_user
from app.core.errors import AppError
from app.core.redis import rate_limit
from app.models import AgentRun, Document
from app.schemas.core import Msg
from app.services import access
from app.services.agents import enqueue_run
from app.services.audit import audit

router = APIRouter(prefix="/intelligence", tags=["intelligence"])

Kind = Literal["research", "analysis", "summary", "comparison", "extraction", "timeline"]


class FieldSpec(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,48}$")
    type: Literal["string", "number", "date", "list", "boolean"] = "string"
    description: str = Field("", max_length=300)
    required: bool = False


class RunIn(BaseModel):
    workspace_id: uuid.UUID
    kind: Kind
    knowledge_base_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    # kind-specific
    question: str | None = Field(None, max_length=2000)
    require_approval: bool = False
    summary_type: Literal["tldr", "executive", "detailed", "key_points", "action_items", "section"] = (
        "executive"
    )
    focus: str | None = Field(None, max_length=300)
    schema_template: Literal["contract", "report", "meeting", "custom"] | None = None
    fields: list[FieldSpec] = Field(default_factory=list, max_length=25)
    config: dict | None = None

    @field_validator("question")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() if v else v


def _params(body: RunIn) -> dict:
    k = body.kind
    if k == "research":
        if not body.question:
            raise AppError("A research question is required.", code="missing_question", status=422)
        return {"question": body.question, "require_approval": body.require_approval, "max_rounds": 2}
    if k == "analysis":
        if len(body.document_ids) != 1:
            raise AppError("Document analysis needs exactly one document.", code="invalid_scope", status=422)
        return {"document_id": str(body.document_ids[0])}
    if k == "comparison":
        if not 2 <= len(body.document_ids) <= 4:
            raise AppError("Select between 2 and 4 documents to compare.", code="invalid_scope", status=422)
        return {"document_ids": [str(d) for d in body.document_ids], "focus": body.focus}
    if k == "summary":
        return {"summary_type": body.summary_type, "focus": body.focus}
    if k == "extraction":
        if body.schema_template and body.schema_template != "custom":
            fields = EXTRACTION_TEMPLATES[body.schema_template]
        elif body.fields:
            fields = [f.model_dump() for f in body.fields]
        else:
            raise AppError(
                "Choose a template or define at least one field.", code="missing_schema", status=422
            )
        return {"schema_name": body.schema_template or "custom", "fields": fields}
    return {}


def run_out(r: AgentRun, full: bool = True) -> dict:
    d = {
        "id": str(r.id),
        "workspace_id": str(r.workspace_id),
        "kind": r.kind,
        "status": r.status,
        "input": r.input,
        "error": r.error,
        "created_at": r.created_at.isoformat(),
        "updated_at": r.updated_at.isoformat(),
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
        "step_count": len(r.steps or []),
    }
    if full:
        d.update({"output": r.output, "steps": r.steps})
    return d


@router.get("/templates")
def templates(_: CurrentUser = Depends(get_current_user)):
    return EXTRACTION_TEMPLATES


@router.post("/runs", status_code=201)
def create_run(body: RunIn, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    access.require_role(db, cu, body.workspace_id, access.WRITE)
    rate_limit(f"agent:{cu.id}", 20)
    kb_ids, doc_ids = access.resolve_scope(
        db, cu, body.workspace_id, body.knowledge_base_ids, body.document_ids
    )
    if body.document_ids:
        not_ready = db.scalar(
            select(func.count())
            .select_from(Document)
            .where(Document.id.in_(doc_ids), Document.status != "completed")
        )
        if not_ready:
            raise AppError("All selected documents must finish processing first.", code="documents_not_ready")
    params = _params(body)
    run = AgentRun(
        workspace_id=body.workspace_id,
        user_id=cu.id,
        kind=body.kind,
        status="queued",
        input={
            "knowledge_base_ids": [str(k) for k in kb_ids],
            "document_ids": [str(d) for d in doc_ids],
            "params": params,
            "config": body.config,
        },
    )
    db.add(run)
    audit(
        db,
        f"agent.{body.kind}.start",
        user_id=cu.id,
        workspace_id=body.workspace_id,
        resource_type="agent_run",
        resource_id=run.id,
    )
    db.commit()
    enqueue_run(run)
    db.refresh(run)
    return run_out(run)


@router.get("/runs")
def list_runs(
    workspace_id: uuid.UUID,
    kind: Kind | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.require_role(db, cu, workspace_id, access.READ)
    stmt = select(AgentRun).where(AgentRun.workspace_id == workspace_id)
    if kind:
        stmt = stmt.where(AgentRun.kind == kind)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(AgentRun.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [run_out(r, full=False) for r in rows],
    }


@router.get("/runs/{run_id}")
def get_run(run_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return run_out(access.get_agent_run(db, cu, run_id))


class ApproveIn(BaseModel):
    sub_questions: list[str] = Field(min_length=1, max_length=8)


@router.post("/runs/{run_id}/approve")
def approve(
    run_id: uuid.UUID,
    body: ApproveIn,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Human-in-the-loop: approve (optionally edit) the research plan, then execution resumes from the checkpoint."""
    run = access.get_agent_run(db, cu, run_id, access.WRITE)
    if run.status != "awaiting_approval":
        raise AppError("This run is not waiting for approval.", code="not_awaiting_approval")
    subs = [q.strip()[:500] for q in body.sub_questions if q.strip()]
    run.state = {
        **(run.state or {}),
        "sub_questions": subs,
        "pending": subs,
        "approved": True,
        "awaiting_approval": False,
    }
    run.input = {**run.input, "params": {**run.input.get("params", {}), "require_approval": False}}
    run.status = "queued"
    audit(
        db,
        "agent.approve",
        user_id=cu.id,
        workspace_id=run.workspace_id,
        resource_type="agent_run",
        resource_id=run.id,
    )
    db.commit()
    enqueue_run(run)
    db.refresh(run)
    return run_out(run)


@router.post("/runs/{run_id}/cancel", response_model=Msg)
def cancel(run_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    run = access.get_agent_run(db, cu, run_id, access.WRITE)
    if run.status in ("completed", "failed", "cancelled"):
        raise AppError("The run has already finished.", code="finished")
    run.cancel_requested = True
    if run.status in ("queued", "awaiting_approval"):
        run.status = "cancelled"
    db.commit()
    return Msg(message="Cancellation requested")


@router.delete("/runs/{run_id}", response_model=Msg)
def delete_run(run_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    run = access.get_agent_run(db, cu, run_id, access.WRITE)
    db.delete(run)
    db.commit()
    return Msg(message="Run deleted")


@router.get("/runs/{run_id}/events")
def run_events(run_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    access.get_agent_run(db, cu, run_id)

    def gen():
        last = None
        for _ in range(1800):
            s = SessionLocal()
            try:
                r = s.get(AgentRun, run_id)
                if r is None:
                    return
                state = (r.status, len(r.steps or []))
                if state != last:
                    last = state
                    yield f"event: run\ndata: {json.dumps(run_out(r, full=False) | {'steps': r.steps})}\n\n"
                if r.status in ("completed", "failed", "cancelled", "awaiting_approval"):
                    return
            finally:
                s.close()
            yield ": heartbeat\n\n"
            time.sleep(1)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
