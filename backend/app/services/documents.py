from __future__ import annotations

import hashlib
import logging
import uuid
from pathlib import PurePath

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.ai.ingestion.validation import validate_upload
from app.core.errors import AppError, Conflict, ServiceUnavailable
from app.models import (
    ACTIVE_STATUSES,
    Chunk,
    Document,
    DocumentStatus,
    DocumentVersion,
    EvaluationQuestion,
    KnowledgeBase,
    MessageCitation,
    ProcessingJob,
    RetrievalResult,
)
from app.services.audit import audit
from app.services.storage import document_prefix, get_storage, make_key

log = logging.getLogger(__name__)


def active_job(db: Session, doc_id: uuid.UUID) -> ProcessingJob | None:
    return db.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.document_id == doc_id, ProcessingJob.status.in_([s.value for s in ACTIVE_STATUSES])
        )
        .order_by(ProcessingJob.created_at.desc())
        .limit(1)
    )


def latest_job(db: Session, doc_id: uuid.UUID) -> ProcessingJob | None:
    return db.scalar(
        select(ProcessingJob)
        .where(ProcessingJob.document_id == doc_id)
        .order_by(ProcessingJob.created_at.desc())
        .limit(1)
    )


def enqueue(db: Session, job: ProcessingJob) -> None:
    """Dispatch after commit. Broker failures mark the job failed instead of leaving it queued forever."""
    from app.workers.tasks import process_document

    try:
        res = process_document.delay(str(job.id))
        if res is not None and getattr(res, "id", None):
            db.execute(update(ProcessingJob).where(ProcessingJob.id == job.id).values(task_id=res.id))
            db.commit()
    except Exception as e:  # noqa: BLE001 - kombu raises various connection errors
        log.exception("enqueue_failed")
        db.rollback()
        job = db.get(ProcessingJob, job.id)
        if job is not None and job.status == DocumentStatus.QUEUED:
            job.status = DocumentStatus.FAILED
            job.error = "The background job queue is unavailable. Retry when the worker is running."
            doc = db.get(Document, job.document_id)
            if doc:
                doc.status, doc.error = DocumentStatus.FAILED, job.error
            db.commit()
        raise ServiceUnavailable(
            "Background processing queue is unavailable; the document was saved and can be retried."
        ) from e


def upload(
    db: Session,
    kb: KnowledgeBase,
    user_id: uuid.UUID,
    file_name: str,
    data: bytes,
    *,
    title: str | None = None,
    tags: dict | None = None,
    allow_duplicate: bool = False,
    is_demo: bool = False,
) -> tuple[Document, ProcessingJob]:
    if kb.status != "active":
        raise AppError(
            "Archived knowledge bases are read-only. Restore it to add documents.", code="kb_archived"
        )
    v = validate_upload(file_name, data)
    digest = hashlib.sha256(data).hexdigest()
    if not allow_duplicate:
        dup = db.scalar(
            select(Document).where(Document.knowledge_base_id == kb.id, Document.sha256 == digest)
        )
        if dup is not None:
            raise Conflict(
                f"This file is already in the knowledge base as '{dup.title}'.",
                code="duplicate_document",
                details={"document_id": str(dup.id)},
            )
    doc = Document(
        workspace_id=kb.workspace_id,
        knowledge_base_id=kb.id,
        title=(title or PurePath(v.safe_name).stem)[:400],
        file_name=v.safe_name,
        file_type=v.file_type,
        mime_type=v.mime_type,
        size_bytes=len(data),
        sha256=digest,
        status=DocumentStatus.UPLOADING,
        tags=tags or {},
        created_by=user_id,
        is_demo=is_demo,
    )
    db.add(doc)
    db.flush()
    key = make_key(kb.workspace_id, doc.id, 1, v.file_type)
    get_storage().put(key, data)
    db.add(
        DocumentVersion(
            document_id=doc.id,
            version=1,
            storage_key=key,
            file_name=v.safe_name,
            sha256=digest,
            size_bytes=len(data),
        )
    )
    doc.status = DocumentStatus.QUEUED
    job = ProcessingJob(document_id=doc.id, workspace_id=kb.workspace_id, status=DocumentStatus.QUEUED)
    db.add(job)
    audit(
        db,
        "document.upload",
        user_id=user_id,
        workspace_id=kb.workspace_id,
        resource_type="document",
        resource_id=doc.id,
        details={"file_name": v.safe_name, "size": len(data), "kb": str(kb.id)},
    )
    db.flush()
    return doc, job


def add_version(db: Session, doc: Document, user_id: uuid.UUID, file_name: str, data: bytes) -> ProcessingJob:
    if active_job(db, doc.id):
        raise Conflict("The document is still processing.", code="job_active")
    v = validate_upload(file_name, data)
    if v.file_type != doc.file_type:
        raise AppError(f"A new version must also be a .{doc.file_type} file.", code="type_mismatch")
    doc.current_version += 1
    key = make_key(doc.workspace_id, doc.id, doc.current_version, v.file_type)
    get_storage().put(key, data)
    digest = hashlib.sha256(data).hexdigest()
    db.add(
        DocumentVersion(
            document_id=doc.id,
            version=doc.current_version,
            storage_key=key,
            file_name=v.safe_name,
            sha256=digest,
            size_bytes=len(data),
        )
    )
    doc.sha256, doc.size_bytes, doc.file_name = digest, len(data), v.safe_name
    audit(
        db,
        "document.new_version",
        user_id=user_id,
        workspace_id=doc.workspace_id,
        resource_type="document",
        resource_id=doc.id,
        details={"version": doc.current_version},
    )
    return _new_job(db, doc, "ingest")


def _new_job(db: Session, doc: Document, kind: str) -> ProcessingJob:
    attempts = (
        db.scalar(select(func.count()).select_from(ProcessingJob).where(ProcessingJob.document_id == doc.id))
        or 0
    )
    job = ProcessingJob(
        document_id=doc.id,
        workspace_id=doc.workspace_id,
        status=DocumentStatus.QUEUED,
        kind=kind,
        attempt=attempts + 1,
    )
    db.add(job)
    doc.status, doc.error = DocumentStatus.QUEUED, None
    db.flush()
    return job


def reprocess(db: Session, doc: Document, user_id: uuid.UUID, *, only_failed: bool = False) -> ProcessingJob:
    if active_job(db, doc.id):
        raise Conflict("The document is already being processed.", code="job_active")
    if only_failed and doc.status not in (DocumentStatus.FAILED, DocumentStatus.CANCELLED):
        raise AppError("Only failed or cancelled documents can be retried.", code="not_failed")
    audit(
        db,
        "document.retry" if only_failed else "document.reprocess",
        user_id=user_id,
        workspace_id=doc.workspace_id,
        resource_type="document",
        resource_id=doc.id,
    )
    return _new_job(db, doc, "reindex" if doc.chunk_count else "ingest")


def cancel(db: Session, doc: Document, user_id: uuid.UUID) -> ProcessingJob:
    job = active_job(db, doc.id)
    if job is None:
        raise AppError("There is no active processing job to cancel.", code="no_active_job")
    job.cancel_requested = True
    if job.status == DocumentStatus.QUEUED:
        job.status = DocumentStatus.CANCELLED
        has_chunks = db.scalar(select(Chunk.id).where(Chunk.document_id == doc.id).limit(1)) is not None
        doc.status = DocumentStatus.COMPLETED if has_chunks else DocumentStatus.CANCELLED
        if job.task_id:
            try:
                from app.workers.celery_app import celery

                celery.control.revoke(job.task_id)
            except Exception:  # noqa: BLE001
                log.warning("revoke_failed", exc_info=True)
    audit(
        db,
        "document.cancel",
        user_id=user_id,
        workspace_id=doc.workspace_id,
        resource_type="document",
        resource_id=doc.id,
    )
    return job


def delete_document(db: Session, doc: Document, user_id: uuid.UUID | None) -> None:
    """Hard delete: original files (all versions), pages, chunks, embeddings and full-text entries
    (cascade), plus scrubbing of derived excerpts kept in chat citations and inspector snapshots."""
    job = active_job(db, doc.id)
    if job:
        job.cancel_requested = True
    _scrub_derived(db, [doc.id])
    prefix = document_prefix(doc.workspace_id, doc.id)
    audit(
        db,
        "document.delete",
        user_id=user_id,
        workspace_id=doc.workspace_id,
        resource_type="document",
        resource_id=doc.id,
        details={"file_name": doc.file_name},
    )
    db.delete(doc)
    db.flush()
    get_storage().delete_prefix(prefix)


def _scrub_derived(db: Session, doc_ids: list[uuid.UUID]) -> None:
    if not doc_ids:
        return
    chunk_ids = select(Chunk.id).where(Chunk.document_id.in_(doc_ids)).scalar_subquery()
    db.execute(
        update(MessageCitation)
        .where(MessageCitation.document_id.in_(doc_ids))
        .values(excerpt="[source document deleted]", valid=False, document_id=None, chunk_id=None)
    )
    db.execute(
        update(RetrievalResult)
        .where(RetrievalResult.chunk_id.in_(chunk_ids))
        .values(snapshot={"deleted": True}, chunk_id=None)
    )
    for q in db.scalars(
        select(EvaluationQuestion).where(EvaluationQuestion.expected_document_ids.overlap(doc_ids))
    ):
        q.expected_document_ids = [d for d in q.expected_document_ids if d not in doc_ids]


def delete_kb_contents(db: Session, kb: KnowledgeBase) -> list[str]:
    docs = list(db.scalars(select(Document).where(Document.knowledge_base_id == kb.id)))
    _scrub_derived(db, [d.id for d in docs])
    for d in docs:
        job = active_job(db, d.id)
        if job:
            job.cancel_requested = True
    return [document_prefix(d.workspace_id, d.id) for d in docs]
