from __future__ import annotations

import io
import json
import time
import uuid
from collections.abc import Iterator

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import SessionLocal, get_db
from app.core.deps import CurrentUser, get_current_user
from app.core.errors import AppError, NotFound, PayloadTooLarge
from app.models import (
    ACTIVE_STATUSES,
    Chunk,
    Document,
    DocumentPage,
    DocumentVersion,
    KnowledgeBase,
    ProcessingJob,
)
from app.schemas.core import Msg, Page
from app.schemas.documents import (
    ChunkOut,
    DocumentOut,
    DocumentUpdate,
    JobOut,
    PageOut,
    UploadResult,
    VersionOut,
)
from app.services import access
from app.services import documents as svc
from app.services.audit import audit
from app.services.storage import get_storage

router = APIRouter(prefix="/documents", tags=["documents"])
SORTS = {
    "created_desc": Document.created_at.desc(),
    "created_asc": Document.created_at.asc(),
    "title": Document.title.asc(),
    "size_desc": Document.size_bytes.desc(),
    "status": Document.status.asc(),
}


def _read_limited(upload: UploadFile) -> bytes:
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = upload.file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLarge(f"'{upload.filename}' exceeds the {get_settings().max_upload_mb} MB limit")
    return data


def _with_progress(db: Session, docs: list[Document]) -> list[DocumentOut]:
    if not docs:
        return []
    kb_names = dict(
        db.execute(
            select(KnowledgeBase.id, KnowledgeBase.name).where(
                KnowledgeBase.id.in_({d.knowledge_base_id for d in docs})
            )
        ).all()
    )
    active_ids = [d.id for d in docs if d.status in ACTIVE_STATUSES]
    progress: dict[uuid.UUID, float] = {}
    if active_ids:
        for j in db.scalars(
            select(ProcessingJob)
            .where(ProcessingJob.document_id.in_(active_ids))
            .order_by(ProcessingJob.created_at)
        ):
            progress[j.document_id] = j.progress
    return [
        DocumentOut.model_validate(d).model_copy(
            update={"knowledge_base_name": kb_names.get(d.knowledge_base_id), "progress": progress.get(d.id)}
        )
        for d in docs
    ]


@router.post("", response_model=UploadResult, status_code=201)
def upload_documents(
    knowledge_base_id: uuid.UUID = Form(...),
    files: list[UploadFile] = File(...),
    title: str | None = Form(None, max_length=400),
    allow_duplicate: bool = Form(False),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb = access.get_kb(db, cu, knowledge_base_id, access.WRITE)
    if len(files) > 20:
        raise AppError("Upload at most 20 files at a time.", code="too_many_files")
    uploaded, errors, jobs = [], [], []
    for f in files:
        try:
            data = _read_limited(f)
            with db.begin_nested():
                doc, job = svc.upload(
                    db,
                    kb,
                    cu.id,
                    f.filename or "document",
                    data,
                    title=title if len(files) == 1 else None,
                    allow_duplicate=allow_duplicate,
                )
            uploaded.append(doc)
            jobs.append(job)
        except AppError as e:
            errors.append(
                {"file_name": f.filename, "code": e.code, "message": e.message, "details": e.details}
            )
    db.commit()
    for j in jobs:
        try:
            svc.enqueue(db, j)
        except AppError as e:
            errors.append({"file_name": None, "code": e.code, "message": e.message})
    for d in uploaded:
        db.refresh(d)
    return UploadResult(uploaded=_with_progress(db, uploaded), errors=errors)


@router.get("", response_model=Page[DocumentOut])
def list_documents(
    workspace_id: uuid.UUID,
    knowledge_base_id: uuid.UUID | None = None,
    status: str | None = Query(None, max_length=20),
    file_type: str | None = Query(None, max_length=10),
    q: str | None = Query(None, max_length=200),
    sort: str = Query("created_desc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.require_role(db, cu, workspace_id, access.READ)
    stmt = select(Document).where(Document.workspace_id == workspace_id)
    if knowledge_base_id:
        stmt = stmt.where(Document.knowledge_base_id == knowledge_base_id)
    if status == "processing":
        stmt = stmt.where(Document.status.in_([s.value for s in ACTIVE_STATUSES]))
    elif status:
        stmt = stmt.where(Document.status == status)
    if file_type:
        stmt = stmt.where(Document.file_type == file_type.lower())
    if q:
        like = f"%{q.replace('%', '').replace('_', '')}%"
        stmt = stmt.where(or_(Document.title.ilike(like), Document.file_name.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    docs = db.scalars(
        stmt.order_by(SORTS.get(sort, SORTS["created_desc"])).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return Page(items=_with_progress(db, list(docs)), total=total, page=page, page_size=page_size)


@router.get("/events")
def document_events(
    workspace_id: uuid.UUID,
    request: Request,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """SSE stream of processing status changes for a workspace (polls the DB once per second)."""
    access.require_role(db, cu, workspace_id, access.READ)

    def gen() -> Iterator[str]:
        last: dict[str, tuple] = {}
        idle = 0
        yield "retry: 3000\n\n"
        while idle < 600:
            s = SessionLocal()
            try:
                rows = s.execute(
                    select(
                        Document.id,
                        Document.status,
                        Document.error,
                        Document.chunk_count,
                        Document.title,
                        ProcessingJob.progress,
                        ProcessingJob.status,
                    )
                    .join(ProcessingJob, ProcessingJob.document_id == Document.id, isouter=True)
                    .where(
                        Document.workspace_id == workspace_id,
                        or_(
                            Document.status.in_([x.value for x in ACTIVE_STATUSES]),
                            Document.updated_at > func.now() - func.make_interval(0, 0, 0, 0, 0, 0, 20),
                        ),
                    )
                    .order_by(ProcessingJob.created_at.desc())
                ).all()
            finally:
                s.close()
            seen: set[str] = set()
            for r in rows:
                did = str(r[0])
                if did in seen:
                    continue
                seen.add(did)
                state = (r[1], r[2], r[3], r[5])
                if last.get(did) != state:
                    last[did] = state
                    yield f"event: document\ndata: {json.dumps({'id': did, 'status': r[1], 'error': r[2], 'chunk_count': r[3], 'title': r[4], 'progress': r[5]})}\n\n"
            idle = 0 if any(r[1] in ACTIVE_STATUSES for r in rows) else idle + 1
            yield ": heartbeat\n\n"
            time.sleep(1)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{doc_id}", response_model=DocumentOut)
def get_document(
    doc_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    return _with_progress(db, [access.get_document(db, cu, doc_id)])[0]


@router.patch("/{doc_id}", response_model=DocumentOut)
def update_document(
    doc_id: uuid.UUID,
    body: DocumentUpdate,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = access.get_document(db, cu, doc_id, access.WRITE)
    if body.title is not None:
        doc.title = body.title.strip()
    if body.tags is not None:
        if len(body.tags) > 20 or any(len(k) > 50 or len(v) > 200 for k, v in body.tags.items()):
            raise AppError(
                "Too many or too long tags (max 20, keys ≤ 50, values ≤ 200 chars).", code="invalid_tags"
            )
        doc.tags = body.tags
    audit(
        db,
        "document.update",
        user_id=cu.id,
        workspace_id=doc.workspace_id,
        resource_type="document",
        resource_id=doc.id,
    )
    db.commit()
    return _with_progress(db, [doc])[0]


@router.delete("/{doc_id}", response_model=Msg)
def delete_document(
    doc_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    doc = access.get_document(db, cu, doc_id, access.WRITE)
    svc.delete_document(db, doc, cu.id)
    db.commit()
    return Msg(
        message="Document and all derived data (pages, chunks, embeddings, index entries) were deleted"
    )


@router.post("/{doc_id}/reprocess", response_model=JobOut)
def reprocess(doc_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    doc = access.get_document(db, cu, doc_id, access.WRITE)
    job = svc.reprocess(db, doc, cu.id)
    db.commit()
    svc.enqueue(db, job)
    db.refresh(job)
    return job


@router.post("/{doc_id}/retry", response_model=JobOut)
def retry(doc_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    doc = access.get_document(db, cu, doc_id, access.WRITE)
    job = svc.reprocess(db, doc, cu.id, only_failed=True)
    db.commit()
    svc.enqueue(db, job)
    db.refresh(job)
    return job


@router.post("/{doc_id}/cancel", response_model=JobOut)
def cancel(doc_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    doc = access.get_document(db, cu, doc_id, access.WRITE)
    job = svc.cancel(db, doc, cu.id)
    db.commit()
    return job


@router.post("/{doc_id}/versions", response_model=JobOut, status_code=201)
def new_version(
    doc_id: uuid.UUID,
    file: UploadFile = File(...),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = access.get_document(db, cu, doc_id, access.WRITE)
    job = svc.add_version(db, doc, cu.id, file.filename or doc.file_name, _read_limited(file))
    db.commit()
    svc.enqueue(db, job)
    db.refresh(job)
    return job


@router.get("/{doc_id}/versions", response_model=list[VersionOut])
def versions(doc_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    access.get_document(db, cu, doc_id)
    return db.scalars(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == doc_id)
        .order_by(DocumentVersion.version.desc())
    ).all()


@router.get("/{doc_id}/jobs", response_model=list[JobOut])
def jobs(doc_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    access.get_document(db, cu, doc_id)
    return db.scalars(
        select(ProcessingJob)
        .where(ProcessingJob.document_id == doc_id)
        .order_by(ProcessingJob.created_at.desc())
        .limit(50)
    ).all()


@router.get("/{doc_id}/pages", response_model=list[PageOut])
def pages(
    doc_id: uuid.UUID,
    page_from: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.get_document(db, cu, doc_id)
    return db.scalars(
        select(DocumentPage)
        .where(DocumentPage.document_id == doc_id, DocumentPage.page_number >= page_from)
        .order_by(DocumentPage.page_number)
        .limit(limit)
    ).all()


@router.get("/{doc_id}/chunks", response_model=Page[ChunkOut])
def chunks(
    doc_id: uuid.UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.get_document(db, cu, doc_id)
    base = select(Chunk).where(Chunk.document_id == doc_id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(base.order_by(Chunk.chunk_index).offset((page - 1) * page_size).limit(page_size)).all()
    return Page(items=[ChunkOut.model_validate(c) for c in rows], total=total, page=page, page_size=page_size)


@router.get("/{doc_id}/chunks/{chunk_id}", response_model=ChunkOut)
def chunk(
    doc_id: uuid.UUID,
    chunk_id: uuid.UUID,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.get_document(db, cu, doc_id)
    c = db.get(Chunk, chunk_id)
    if c is None or c.document_id != doc_id:
        raise NotFound("Chunk not found")
    return c


SAFE_INLINE = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg"}


@router.get("/{doc_id}/file")
def download(
    doc_id: uuid.UUID,
    inline: bool = False,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Original file. Only PDF/PNG/JPEG may render inline; everything else (incl. HTML) is forced to download
    and served with a sandboxing CSP so uploaded active content can never execute in our origin."""
    doc = access.get_document(db, cu, doc_id)
    ver = db.scalar(
        select(DocumentVersion).where(
            DocumentVersion.document_id == doc.id, DocumentVersion.version == doc.current_version
        )
    )
    if ver is None:
        raise NotFound("File not found")
    data = get_storage().get(ver.storage_key)
    disposition = "inline" if inline and doc.file_type in SAFE_INLINE else "attachment"
    ascii_name = doc.file_name.encode("ascii", "ignore").decode() or "document"
    return Response(
        data,
        media_type=SAFE_INLINE.get(doc.file_type, "application/octet-stream"),
        headers={
            "Content-Disposition": f'{disposition}; filename="{ascii_name}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "private, max-age=300",
        },
    )


@router.get("/{doc_id}/pages/{page_number}/render")
def render_page(
    doc_id: uuid.UUID,
    page_number: int,
    highlight_chunk: uuid.UUID | None = None,
    highlight_text: str | None = Query(None, max_length=600),
    zoom: float = Query(1.5, ge=0.5, le=3.0),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Render a PDF page to PNG with cited passages highlighted (PyMuPDF text search)."""
    import pymupdf

    from app.ai.text import split_sentences

    doc = access.get_document(db, cu, doc_id)
    if doc.file_type != "pdf":
        raise AppError("Page rendering is only available for PDF documents.", code="not_pdf")
    ver = db.scalar(
        select(DocumentVersion).where(
            DocumentVersion.document_id == doc.id, DocumentVersion.version == doc.current_version
        )
    )
    pdf = pymupdf.open(stream=get_storage().get(ver.storage_key), filetype="pdf")
    if not 1 <= page_number <= pdf.page_count:
        raise NotFound("Page not found")
    page = pdf[page_number - 1]
    needles: list[str] = []
    if highlight_chunk:
        c = db.get(Chunk, highlight_chunk)
        if c is not None and c.document_id == doc.id:
            needles += [s for s in split_sentences(c.content) if not s.startswith("|")]
    if highlight_text:
        needles += split_sentences(highlight_text)
    hits = 0
    first_y: float | None = None
    for n in needles[:40]:
        probe = n.strip()[:80]
        if len(probe) < 12:
            continue
        for rect in page.search_for(probe, quads=False)[:5]:
            annot = page.add_highlight_annot(rect)
            annot.set_colors(stroke=(1, 0.85, 0.2))
            annot.update(opacity=0.45)
            hits += 1
            first_y = rect.y0 if first_y is None else min(first_y, rect.y0)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), annots=True)
    buf = io.BytesIO(pix.tobytes("png"))
    return Response(
        buf.getvalue(),
        media_type="image/png",
        headers={
            "X-Highlight-Count": str(hits),
            # vertical position (0..1) of the first highlight, so the viewer can scroll to it
            "X-Highlight-Y": f"{(first_y or 0) / page.rect.height:.4f}",
            "Cache-Control": "private, max-age=60",
            "Access-Control-Expose-Headers": "X-Highlight-Count, X-Highlight-Y",
        },
    )
