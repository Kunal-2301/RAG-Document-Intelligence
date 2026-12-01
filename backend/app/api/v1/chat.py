from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse, StreamingResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from app.ai.config import GenerationConfig, RetrievalConfig
from app.core.config import get_settings
from app.core.db import get_db
from app.core.deps import CurrentUser, get_current_user
from app.core.errors import AppError
from app.core.redis import rate_limit
from app.models import Conversation, Message
from app.models.base import utcnow
from app.schemas.chat import AskIn, ConversationIn, ConversationOut, ConversationUpdate
from app.schemas.core import Msg, Page
from app.services import access
from app.services.audit import audit
from app.services.chat import message_payload, stream_turn

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("/conversations", response_model=ConversationOut, status_code=201)
def create_conversation(
    body: ConversationIn, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    kb_ids, doc_ids = access.resolve_scope(
        db, cu, body.workspace_id, body.knowledge_base_ids, body.document_ids
    )
    conv = Conversation(
        workspace_id=body.workspace_id,
        user_id=cu.id,
        title=body.title or "New conversation",
        knowledge_base_ids=kb_ids,
        document_ids=doc_ids,
        answer_style=body.answer_style,
    )
    db.add(conv)
    db.commit()
    return conv


@router.get("/conversations", response_model=Page[ConversationOut])
def list_conversations(
    workspace_id: uuid.UUID,
    q: str | None = Query(None, max_length=200),
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.require_role(db, cu, workspace_id, access.READ)
    stmt = select(Conversation).where(
        Conversation.workspace_id == workspace_id, Conversation.user_id == cu.id
    )
    if q:
        stmt = stmt.where(Conversation.title.ilike(f"%{q.replace('%', '').replace('_', '')}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    convs = db.scalars(
        stmt.order_by(Conversation.updated_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    counts = (
        dict(
            db.execute(
                select(Message.conversation_id, func.count())
                .where(Message.conversation_id.in_([c.id for c in convs]))
                .group_by(Message.conversation_id)
            ).all()
        )
        if convs
        else {}
    )
    items = [
        ConversationOut.model_validate(c).model_copy(update={"message_count": counts.get(c.id, 0)})
        for c in convs
    ]
    return Page(items=items, total=total, page=page, page_size=page_size)


@router.get("/conversations/{conv_id}")
def get_conversation(
    conv_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    conv = access.get_conversation(db, cu, conv_id)
    msgs = db.scalars(
        select(Message)
        .options(selectinload(Message.citations))
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at)
    ).all()
    return {
        **ConversationOut.model_validate(conv).model_dump(mode="json"),
        "messages": [message_payload(m) for m in msgs],
    }


@router.patch("/conversations/{conv_id}", response_model=ConversationOut)
def update_conversation(
    conv_id: uuid.UUID,
    body: ConversationUpdate,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = access.get_conversation(db, cu, conv_id)
    if body.title is not None:
        conv.title = body.title.strip()
    if body.knowledge_base_ids is not None or body.document_ids is not None:
        kb_ids, doc_ids = access.resolve_scope(
            db,
            cu,
            conv.workspace_id,
            body.knowledge_base_ids if body.knowledge_base_ids is not None else conv.knowledge_base_ids,
            body.document_ids if body.document_ids is not None else conv.document_ids,
        )
        conv.knowledge_base_ids, conv.document_ids = kb_ids, doc_ids
    if body.answer_style is not None:
        conv.answer_style = body.answer_style
    conv.updated_at = utcnow()
    db.commit()
    return conv


@router.delete("/conversations/{conv_id}", response_model=Msg)
def delete_conversation(
    conv_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    conv = access.get_conversation(db, cu, conv_id)
    audit(
        db,
        "conversation.delete",
        user_id=cu.id,
        workspace_id=conv.workspace_id,
        resource_type="conversation",
        resource_id=conv.id,
    )
    db.delete(conv)
    db.commit()
    return Msg(message="Conversation deleted")


@router.post("/conversations/{conv_id}/clear", response_model=Msg)
def clear_conversation(
    conv_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    conv = access.get_conversation(db, cu, conv_id)
    db.execute(delete(Message).where(Message.conversation_id == conv.id))
    conv.title = "New conversation"
    db.commit()
    return Msg(message="Conversation cleared")


@router.post("/conversations/{conv_id}/messages")
def ask(
    conv_id: uuid.UUID,
    body: AskIn,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Streams Server-Sent Events: start, status, retrieval, token*, [reset], done | error."""
    conv = access.get_conversation(db, cu, conv_id)
    access.require_role(db, cu, conv.workspace_id, access.READ)
    rate_limit(f"chat:{cu.id}", get_settings().rate_limit_chat_per_minute)
    if not conv.knowledge_base_ids:
        raise AppError("This conversation has no knowledge base selected.", code="empty_scope")
    override: dict = {}
    if body.retrieval:
        override["retrieval"] = RetrievalConfig(**body.retrieval).model_dump(exclude_unset=True)
    if body.generation:
        override["generation"] = GenerationConfig(**body.generation).model_dump(exclude_unset=True)
    return StreamingResponse(
        stream_turn(conv.id, cu.id, body.content.strip(), body.answer_style, override),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/conversations/{conv_id}/export")
def export_conversation(
    conv_id: uuid.UUID,
    format: str = Query("md", pattern="^(md|json)$"),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = access.get_conversation(db, cu, conv_id)
    msgs = db.scalars(
        select(Message)
        .options(selectinload(Message.citations))
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at)
    ).all()
    if format == "json":
        body = json.dumps(
            {"title": conv.title, "messages": [message_payload(m) for m in msgs]}, indent=2, default=str
        )
        return PlainTextResponse(
            body,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="conversation.json"'},
        )
    lines = [f"# {conv.title}", "", f"_Exported from DocuMind AI on {utcnow():%Y-%m-%d %H:%M} UTC_", ""]
    for m in msgs:
        lines.append(f"## {'You' if m.role == 'user' else 'DocuMind AI'}")
        lines.append("")
        lines.append(m.content)
        if m.role == "assistant":
            if m.evidence_quality:
                lines += ["", f"*Evidence quality: {m.evidence_quality}*"]
            used = [c for c in m.citations if c.used_in_answer]
            if used:
                lines += ["", "**Sources**", ""]
                for c in used:
                    loc = f", p. {c.page}" if c.page else ""
                    flag = "" if c.valid else " (citation could not be validated)"
                    lines.append(f"- [S{c.marker}] {c.document_title} ({c.file_name}{loc}){flag}")
        lines.append("")
    return PlainTextResponse(
        "\n".join(lines),
        media_type="text/markdown",
        headers={"Content-Disposition": 'attachment; filename="conversation.md"'},
    )
