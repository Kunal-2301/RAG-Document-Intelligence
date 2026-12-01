"""Data retention: purge documents and conversations older than a workspace's retention period, plus expired
sessions and auth tokens. Runs daily via Celery beat (see workers/celery_app.py) or on demand."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import delete, select

from app.core.db import session_scope
from app.models import AuthToken, Conversation, Document, UserSession, Workspace
from app.models.base import utcnow
from app.services.audit import audit
from app.services.documents import delete_document

log = logging.getLogger("documind.retention")


def purge_expired() -> dict[str, int]:
    stats = {"documents": 0, "conversations": 0, "sessions": 0, "tokens": 0}
    now = utcnow()
    with session_scope() as db:
        for ws in db.scalars(select(Workspace).where(Workspace.retention_days.is_not(None))):
            cutoff = now - timedelta(days=ws.retention_days)
            old_docs = db.scalars(
                select(Document).where(Document.workspace_id == ws.id, Document.created_at < cutoff)
            ).all()
            for d in old_docs:
                delete_document(db, d, None)
            res = db.execute(
                delete(Conversation).where(
                    Conversation.workspace_id == ws.id, Conversation.updated_at < cutoff
                )
            )
            if old_docs or res.rowcount:
                audit(
                    db,
                    "retention.purge",
                    workspace_id=ws.id,
                    details={
                        "documents": len(old_docs),
                        "conversations": res.rowcount,
                        "retention_days": ws.retention_days,
                    },
                )
            stats["documents"] += len(old_docs)
            stats["conversations"] += res.rowcount or 0
        grace = now - timedelta(days=7)
        stats["sessions"] = (
            db.execute(
                delete(UserSession).where((UserSession.expires_at < now) | (UserSession.revoked_at < grace))
            ).rowcount
            or 0
        )
        stats["tokens"] = (
            db.execute(
                delete(AuthToken).where((AuthToken.expires_at < now) | (AuthToken.used_at.is_not(None)))
            ).rowcount
            or 0
        )
    log.info("retention_purge", extra=stats)
    return stats
