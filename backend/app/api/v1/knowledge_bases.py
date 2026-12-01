from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import case, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.embeddings.providers import CATALOG, default_embedding
from app.core.db import get_db
from app.core.deps import CurrentUser, get_current_user
from app.core.errors import AppError, Conflict
from app.models import ACTIVE_STATUSES, ChunkEmbedding, Document, DocumentStatus, KnowledgeBase
from app.schemas.core import KnowledgeBaseIn, KnowledgeBaseOut, KnowledgeBaseStats, KnowledgeBaseUpdate, Msg
from app.services import access
from app.services import documents as doc_svc
from app.services.audit import audit
from app.services.storage import get_storage

router = APIRouter(prefix="/knowledge-bases", tags=["knowledge-bases"])


def kb_stats(db: Session, kb_ids: list[uuid.UUID]) -> dict[uuid.UUID, KnowledgeBaseStats]:
    if not kb_ids:
        return {}
    active = [s.value for s in ACTIVE_STATUSES]
    rows = db.execute(
        select(
            Document.knowledge_base_id,
            func.count(Document.id),
            func.count(case((Document.status == DocumentStatus.COMPLETED, 1))),
            func.count(case((Document.status == DocumentStatus.FAILED, 1))),
            func.count(case((Document.status.in_(active), 1))),
            func.coalesce(func.sum(Document.chunk_count), 0),
            func.coalesce(func.sum(Document.page_count), 0),
            func.coalesce(func.sum(Document.size_bytes), 0),
        )
        .where(Document.knowledge_base_id.in_(kb_ids))
        .group_by(Document.knowledge_base_id)
    ).all()
    out = {k: KnowledgeBaseStats() for k in kb_ids}
    for r in rows:
        out[r[0]] = KnowledgeBaseStats(
            document_count=r[1],
            completed_count=r[2],
            failed_count=r[3],
            processing_count=r[4],
            chunk_count=r[5],
            page_count=r[6],
            total_bytes=r[7],
        )
    return out


def _out(kb: KnowledgeBase, stats: KnowledgeBaseStats | None = None) -> KnowledgeBaseOut:
    return KnowledgeBaseOut.model_validate(kb).model_copy(update={"stats": stats})


@router.get("/embedding-models")
def embedding_models(_: CurrentUser = Depends(get_current_user)):
    p, m, d = default_embedding()
    return {
        "default": {"provider": p, "model": m, "dim": d},
        "models": [
            {
                "provider": c.provider,
                "model": c.model,
                "dim": c.dim,
                "description": c.description,
                "semantic": c.semantic,
            }
            for c in CATALOG
        ],
    }


@router.get("", response_model=list[KnowledgeBaseOut])
def list_kbs(
    workspace_id: uuid.UUID,
    status: str | None = Query(None, pattern="^(active|archived)$"),
    q: str | None = Query(None, max_length=200),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.require_role(db, cu, workspace_id, access.READ)
    stmt = select(KnowledgeBase).where(KnowledgeBase.workspace_id == workspace_id)
    if status:
        stmt = stmt.where(KnowledgeBase.status == status)
    if q:
        stmt = stmt.where(KnowledgeBase.name.ilike(f"%{q.replace('%', '').replace('_', '')}%"))
    kbs = db.scalars(stmt.order_by(KnowledgeBase.status, KnowledgeBase.updated_at.desc())).all()
    stats = kb_stats(db, [k.id for k in kbs])
    return [_out(k, stats.get(k.id)) for k in kbs]


@router.post("", response_model=KnowledgeBaseOut, status_code=201)
def create_kb(
    body: KnowledgeBaseIn, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    access.require_role(db, cu, body.workspace_id, access.WRITE)
    provider, model, dim = default_embedding()
    kb = KnowledgeBase(
        workspace_id=body.workspace_id,
        name=body.name.strip(),
        description=body.description,
        instructions=body.instructions,
        embedding_provider=provider,
        embedding_model=model,
        embedding_dim=dim,
        chunking_config=body.chunking_config.model_dump(),
        retrieval_config=body.retrieval_config.model_dump(),
        created_by=cu.id,
    )
    db.add(kb)
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        raise Conflict("A knowledge base with this name already exists in the workspace.") from e
    audit(
        db,
        "kb.create",
        user_id=cu.id,
        workspace_id=kb.workspace_id,
        resource_type="knowledge_base",
        resource_id=kb.id,
    )
    db.commit()
    return _out(kb, KnowledgeBaseStats())


@router.get("/{kb_id}", response_model=KnowledgeBaseOut)
def get_kb(kb_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    kb = access.get_kb(db, cu, kb_id)
    return _out(kb, kb_stats(db, [kb.id])[kb.id])


@router.patch("/{kb_id}", response_model=KnowledgeBaseOut)
def update_kb(
    kb_id: uuid.UUID,
    body: KnowledgeBaseUpdate,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb = access.get_kb(db, cu, kb_id, access.WRITE)
    changed = body.model_dump(exclude_unset=True)
    if "name" in changed:
        kb.name = body.name.strip()
    for f in ("description", "instructions", "status"):
        if f in changed:
            setattr(kb, f, getattr(body, f))
    chunking_changed = False
    if body.chunking_config is not None:
        new = body.chunking_config.model_dump()
        chunking_changed = new != kb.chunking_config
        kb.chunking_config = new
    if body.retrieval_config is not None:
        kb.retrieval_config = body.retrieval_config.model_dump()
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        raise Conflict("A knowledge base with this name already exists in the workspace.") from e
    audit(
        db,
        "kb.update",
        user_id=cu.id,
        workspace_id=kb.workspace_id,
        resource_type="knowledge_base",
        resource_id=kb.id,
        details={"fields": sorted(changed)},
    )
    db.commit()
    out = _out(kb, kb_stats(db, [kb.id])[kb.id])
    if chunking_changed:
        out.notice = (
            "Chunking settings changed. Re-index the knowledge base to apply them to existing documents."
        )
    return out


@router.delete("/{kb_id}", response_model=Msg)
def delete_kb(kb_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    kb = access.get_kb(db, cu, kb_id, access.MANAGE)
    prefixes = doc_svc.delete_kb_contents(db, kb)
    audit(
        db,
        "kb.delete",
        user_id=cu.id,
        workspace_id=kb.workspace_id,
        resource_type="knowledge_base",
        resource_id=kb.id,
        details={"name": kb.name, "documents": len(prefixes)},
    )
    db.delete(kb)
    db.commit()
    storage = get_storage()
    for p in prefixes:
        storage.delete_prefix(p)
    return Msg(message="Knowledge base and all of its documents were deleted")


@router.post("/{kb_id}/reindex", response_model=Msg)
def reindex_kb(kb_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    kb = access.get_kb(db, cu, kb_id, access.WRITE)
    if kb.status != "active":
        raise AppError("Restore the knowledge base before re-indexing.", code="kb_archived")
    docs = db.scalars(select(Document).where(Document.knowledge_base_id == kb.id)).all()
    jobs = []
    for d in docs:
        if doc_svc.active_job(db, d.id) is None:
            jobs.append(doc_svc.reprocess(db, d, cu.id))
    audit(
        db,
        "kb.reindex",
        user_id=cu.id,
        workspace_id=kb.workspace_id,
        resource_type="knowledge_base",
        resource_id=kb.id,
        details={"documents": len(jobs)},
    )
    db.commit()
    for j in jobs:
        doc_svc.enqueue(db, j)
    return Msg(message=f"Re-indexing {len(jobs)} document(s)")


class EmbeddingChange(BaseModel):
    provider: str
    model: str


@router.post("/{kb_id}/embedding-model", response_model=KnowledgeBaseOut)
def change_embedding_model(
    kb_id: uuid.UUID,
    body: EmbeddingChange,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Switching models re-embeds every document; old vectors are dropped so dimensions never mix."""
    kb = access.get_kb(db, cu, kb_id, access.MANAGE)
    info = next((c for c in CATALOG if c.provider == body.provider and c.model == body.model), None)
    if info is None:
        raise AppError("Unknown embedding model", code="unknown_model")
    if (kb.embedding_provider, kb.embedding_model) == (info.provider, info.model):
        return _out(kb, kb_stats(db, [kb.id])[kb.id])
    if db.scalar(
        select(func.count())
        .select_from(Document)
        .where(Document.knowledge_base_id == kb.id, Document.status.in_([s.value for s in ACTIVE_STATUSES]))
    ):
        raise Conflict("Wait for processing documents to finish before changing the embedding model.")
    db.execute(delete(ChunkEmbedding).where(ChunkEmbedding.knowledge_base_id == kb.id))
    kb.embedding_provider, kb.embedding_model, kb.embedding_dim = info.provider, info.model, info.dim
    docs = db.scalars(select(Document).where(Document.knowledge_base_id == kb.id)).all()
    jobs = [doc_svc.reprocess(db, d, cu.id) for d in docs]
    audit(
        db,
        "kb.embedding_model_change",
        user_id=cu.id,
        workspace_id=kb.workspace_id,
        resource_type="knowledge_base",
        resource_id=kb.id,
        details={"model": info.model, "dim": info.dim},
    )
    db.commit()
    for j in jobs:
        doc_svc.enqueue(db, j)
    return _out(kb, kb_stats(db, [kb.id])[kb.id])
