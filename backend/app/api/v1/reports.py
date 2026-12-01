from __future__ import annotations

import re
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import CurrentUser, get_current_user
from app.core.errors import AppError, NotFound
from app.models import Report, ReportSection
from app.models.base import utcnow
from app.schemas.core import Msg
from app.services import access
from app.services.audit import audit
from app.services.reports import TEMPLATES, create_sections, report_docx, report_markdown, report_pdf

router = APIRouter(prefix="/reports", tags=["reports"])

ReportType = Literal[
    "research",
    "executive_summary",
    "document_analysis",
    "comparison",
    "compliance_checklist",
    "meeting_brief",
    "technical",
    "custom",
]


class SectionSpec(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    instructions: str = Field("", max_length=1000)


class ReportIn(BaseModel):
    workspace_id: uuid.UUID
    title: str = Field(min_length=1, max_length=300)
    report_type: ReportType = "research"
    topic: str = Field(min_length=3, max_length=2000)
    knowledge_base_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    sections: list[SectionSpec] = Field(default_factory=list, max_length=20)


class ReportUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    topic: str | None = Field(None, min_length=3, max_length=2000)


class SectionUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    content: str | None = Field(None, max_length=50000)
    instructions: str | None = Field(None, max_length=1000)
    position: int | None = Field(None, ge=0, le=100)


def _sec(s: ReportSection) -> dict:
    return {
        "id": str(s.id),
        "position": s.position,
        "title": s.title,
        "instructions": s.instructions,
        "content": s.content,
        "citations": s.citations,
        "evidence_quality": s.evidence_quality,
        "status": s.status,
        "edited": s.edited,
        "updated_at": s.updated_at.isoformat(),
    }


def _out(db: Session, r: Report, full: bool = True) -> dict:
    d = {
        "id": str(r.id),
        "workspace_id": str(r.workspace_id),
        "title": r.title,
        "report_type": r.report_type,
        "topic": r.topic,
        "status": r.status,
        "progress": r.progress,
        "error": r.error,
        "knowledge_base_ids": [str(x) for x in r.knowledge_base_ids],
        "document_ids": [str(x) for x in r.document_ids],
        "created_at": r.created_at.isoformat(),
        "updated_at": r.updated_at.isoformat(),
    }
    if full:
        secs = db.scalars(
            select(ReportSection).where(ReportSection.report_id == r.id).order_by(ReportSection.position)
        ).all()
        d["sections"] = [_sec(s) for s in secs]
    return d


def _enqueue(report_id: uuid.UUID, section_id: uuid.UUID | None = None) -> None:
    from app.workers.tasks import generate_report

    generate_report.delay(str(report_id), str(section_id) if section_id else None)


@router.get("/templates")
def templates(_: CurrentUser = Depends(get_current_user)):
    return {
        k: [
            {"title": t, "instructions": "" if i == "__summary__" else i, "synthesised": i == "__summary__"}
            for t, i in v
        ]
        for k, v in TEMPLATES.items()
    }


@router.get("")
def list_reports(
    workspace_id: uuid.UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.require_role(db, cu, workspace_id, access.READ)
    stmt = select(Report).where(Report.workspace_id == workspace_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(Report.updated_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {"total": total, "items": [_out(db, r, full=False) for r in rows]}


@router.post("", status_code=201)
def create_report(body: ReportIn, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    access.require_role(db, cu, body.workspace_id, access.WRITE)
    if body.report_type == "custom" and not body.sections:
        raise AppError("Custom reports need at least one section.", code="missing_sections", status=422)
    kb_ids, doc_ids = access.resolve_scope(
        db, cu, body.workspace_id, body.knowledge_base_ids, body.document_ids
    )
    if not kb_ids:
        raise AppError("Create a knowledge base with documents first.", code="empty_scope")
    r = Report(
        workspace_id=body.workspace_id,
        title=body.title.strip(),
        report_type=body.report_type,
        topic=body.topic.strip(),
        knowledge_base_ids=kb_ids,
        document_ids=doc_ids,
        status="queued",
        created_by=cu.id,
    )
    db.add(r)
    db.flush()
    db.add_all(create_sections(r, [s.model_dump() for s in body.sections] if body.sections else None))
    audit(
        db,
        "report.create",
        user_id=cu.id,
        workspace_id=r.workspace_id,
        resource_type="report",
        resource_id=r.id,
    )
    db.commit()
    _enqueue(r.id)
    db.refresh(r)
    return _out(db, r)


@router.get("/{report_id}")
def get_report(
    report_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    return _out(db, access.get_report(db, cu, report_id))


@router.patch("/{report_id}")
def update_report(
    report_id: uuid.UUID,
    body: ReportUpdate,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    r = access.get_report(db, cu, report_id, access.WRITE)
    if body.title is not None:
        r.title = body.title.strip()
    if body.topic is not None:
        r.topic = body.topic.strip()
    db.commit()
    return _out(db, r)


@router.delete("/{report_id}", response_model=Msg)
def delete_report(
    report_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    r = access.get_report(db, cu, report_id, access.WRITE)
    db.delete(r)
    db.commit()
    return Msg(message="Report deleted")


@router.post("/{report_id}/regenerate")
def regenerate(
    report_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    r = access.get_report(db, cu, report_id, access.WRITE)
    if r.status in ("queued", "running"):
        raise AppError("The report is already being generated.", code="busy")
    r.status, r.progress = "queued", 0.0
    db.commit()
    _enqueue(r.id)
    db.refresh(r)
    return _out(db, r)


@router.post("/{report_id}/sections", status_code=201)
def add_section(
    report_id: uuid.UUID,
    body: SectionSpec,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    r = access.get_report(db, cu, report_id, access.WRITE)
    pos = (
        db.scalar(select(func.max(ReportSection.position)).where(ReportSection.report_id == r.id)) or 0
    ) + 1
    s = ReportSection(report_id=r.id, position=pos, title=body.title, instructions=body.instructions)
    db.add(s)
    db.commit()
    return _sec(s)


def _section(db: Session, r: Report, section_id: uuid.UUID) -> ReportSection:
    s = db.get(ReportSection, section_id)
    if s is None or s.report_id != r.id:
        raise NotFound("Section not found")
    return s


@router.patch("/{report_id}/sections/{section_id}")
def edit_section(
    report_id: uuid.UUID,
    section_id: uuid.UUID,
    body: SectionUpdate,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    r = access.get_report(db, cu, report_id, access.WRITE)
    s = _section(db, r, section_id)
    if body.title is not None:
        s.title = body.title
    if body.instructions is not None:
        s.instructions = body.instructions
    if body.position is not None:
        s.position = body.position
    if body.content is not None:
        s.content = body.content
        s.edited = True
        # keep only citations still referenced after a manual edit
        markers = {int(m) for m in re.findall(r"\[S(\d+)\]", body.content)}
        s.citations = [c for c in (s.citations or []) if c["marker"] in markers]
    r.updated_at = utcnow()
    db.commit()
    return _sec(s)


@router.delete("/{report_id}/sections/{section_id}", response_model=Msg)
def delete_section(
    report_id: uuid.UUID,
    section_id: uuid.UUID,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    r = access.get_report(db, cu, report_id, access.WRITE)
    db.delete(_section(db, r, section_id))
    db.commit()
    return Msg(message="Section deleted")


@router.post("/{report_id}/sections/{section_id}/regenerate")
def regenerate_section(
    report_id: uuid.UUID,
    section_id: uuid.UUID,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    r = access.get_report(db, cu, report_id, access.WRITE)
    s = _section(db, r, section_id)
    if r.status in ("queued", "running"):
        raise AppError("The report is already being generated.", code="busy")
    s.status = "queued"
    r.status = "queued"
    db.commit()
    _enqueue(r.id, s.id)
    db.refresh(s)
    return _sec(s)


@router.get("/{report_id}/export")
def export(
    report_id: uuid.UUID,
    format: Literal["md", "pdf", "docx"] = "md",
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    r = access.get_report(db, cu, report_id)
    secs = list(
        db.scalars(
            select(ReportSection).where(ReportSection.report_id == r.id).order_by(ReportSection.position)
        )
    )
    slug = re.sub(r"[^a-z0-9]+", "-", r.title.lower()).strip("-")[:60] or "report"
    audit(
        db,
        "report.export",
        user_id=cu.id,
        workspace_id=r.workspace_id,
        resource_type="report",
        resource_id=r.id,
        details={"format": format},
    )
    db.commit()
    if format == "pdf":
        return Response(
            report_pdf(r, secs),
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{slug}.pdf"'},
        )
    if format == "docx":
        return Response(
            report_docx(r, secs),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f'attachment; filename="{slug}.docx"'},
        )
    return Response(
        report_markdown(r, secs),
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{slug}.md"'},
    )
