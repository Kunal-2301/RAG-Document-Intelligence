from __future__ import annotations

import contextvars
import json
import logging
import queue
import threading
import uuid
from collections.abc import Iterator

from sqlalchemy import select

from app.ai.providers.llm import UsageContext, usage_ctx
from app.ai.text import truncate
from app.core.db import SessionLocal
from app.models import Conversation, Message, MessageCitation
from app.models.base import utcnow
from app.services.rag import AnswerResult, RAGRunner, effective_config

log = logging.getLogger("documind.chat")


def sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def history_for(db, conv_id: uuid.UUID, before: uuid.UUID | None = None) -> list[dict]:
    msgs = db.scalars(
        select(Message)
        .where(Message.conversation_id == conv_id, Message.status == "completed")
        .order_by(Message.created_at)
    ).all()
    return [{"role": m.role, "content": m.content} for m in msgs if m.id != before][-8:]


def message_payload(m: Message) -> dict:
    return {
        "id": str(m.id),
        "role": m.role,
        "content": m.content,
        "status": m.status,
        "evidence_quality": m.evidence_quality,
        "evidence_details": m.evidence_details,
        "generation_mode": m.generation_mode,
        "model": m.model,
        "retrieval_execution_id": str(m.retrieval_execution_id) if m.retrieval_execution_id else None,
        "usage": m.usage,
        "created_at": m.created_at.isoformat(),
        "citations": [
            {
                "id": str(c.id),
                "marker": c.marker,
                "chunk_id": str(c.chunk_id) if c.chunk_id else None,
                "document_id": str(c.document_id) if c.document_id else None,
                "document_title": c.document_title,
                "file_name": c.file_name,
                "page": c.page,
                "section": c.section,
                "excerpt": c.excerpt,
                "valid": c.valid,
                "support_score": c.support_score,
                "used_in_answer": c.used_in_answer,
            }
            for c in m.citations
        ],
    }


HEARTBEAT_SECONDS = 10.0


def stream_turn(
    conv_id: uuid.UUID, user_id: uuid.UUID, question: str, style: str | None, override: dict | None
) -> Iterator[str]:
    """Run the turn in a worker thread and emit SSE keep-alive comments while it blocks (model loading,
    retrieval, a slow first LLM token). Proxies drop idle streams (Next.js rewrites after 30 s, nginx after
    60 s); heartbeats keep the connection alive. A client disconnect closes the inner generator, which
    persists the partial answer as cancelled."""
    q: queue.Queue = queue.Queue(maxsize=256)
    stop = threading.Event()
    inner = _stream_turn(conv_id, user_id, question, style, override)

    def run() -> None:
        try:
            for item in inner:
                q.put(("item", item))
                if stop.is_set():
                    inner.close()
                    break
        except Exception as e:  # noqa: BLE001
            q.put(("error", e))
        finally:
            q.put(("end", None))

    ctx = contextvars.copy_context()
    threading.Thread(target=lambda: ctx.run(run), name="chat-turn", daemon=True).start()
    try:
        while True:
            try:
                kind, val = q.get(timeout=HEARTBEAT_SECONDS)
            except queue.Empty:
                yield ": keep-alive\n\n"
                continue
            if kind == "item":
                yield val
            elif kind == "error":
                log.error("chat_stream_thread_failed", exc_info=val)
                yield sse("error", {"message": "The answer could not be generated. Please try again."})
                return
            else:
                return
    finally:
        stop.set()


def _stream_turn(
    conv_id: uuid.UUID, user_id: uuid.UUID, question: str, style: str | None, override: dict | None
) -> Iterator[str]:
    """Generator for the SSE response. Uses its own DB session (the request session is closed by then)."""
    db = SessionLocal()
    assistant: Message | None = None
    partial: list[str] = []
    finished = False
    try:
        conv = db.get(Conversation, conv_id)
        usage_ctx.set(UsageContext(conv.workspace_id, user_id, "chat"))
        history = history_for(db, conv.id)
        user_msg = Message(conversation_id=conv.id, role="user", content=question)
        db.add(user_msg)
        if conv.title == "New conversation":
            conv.title = truncate(question.strip().replace("\n", " "), 80)
        conv.updated_at = utcnow()
        assistant = Message(conversation_id=conv.id, role="assistant", content="", status="streaming")
        db.add(assistant)
        db.commit()
        yield sse(
            "start",
            {
                "user_message_id": str(user_msg.id),
                "assistant_message_id": str(assistant.id),
                "conversation_title": conv.title,
            },
        )

        cfg = effective_config(db, conv.workspace_id, conv.knowledge_base_ids, override)
        runner = RAGRunner(
            db,
            conv.workspace_id,
            conv.knowledge_base_ids,
            cfg,
            conv.document_ids,
            user_id=user_id,
            source="chat",
        )
        result: AnswerResult | None = None
        for ev in runner.stream(question, history, style or conv.answer_style):
            if ev["event"] == "token":
                partial.append(ev["data"]["text"])
                yield sse("token", ev["data"])
            elif ev["event"] == "reset":
                partial.clear()
                yield sse("reset", {})
            elif ev["event"] == "result":
                result = ev["data"]
            else:
                yield sse(ev["event"], ev["data"])
        assert result is not None
        assistant = db.get(Message, assistant.id)
        assistant.content = result.answer
        assistant.status = "completed"
        assistant.evidence_quality = result.evidence_quality
        assistant.evidence_details = {
            **result.evidence_details,
            "validation": result.validation,
            "verification": result.verification,
            "notice": result.notice,
        }
        assistant.generation_mode = result.mode
        assistant.model = result.model
        assistant.retrieval_execution_id = result.outcome.execution_id
        assistant.usage = {k: v for k, v in result.timings.items()}
        for c in result.citations:
            db.add(
                MessageCitation(
                    message_id=assistant.id,
                    marker=c["marker"],
                    chunk_id=uuid.UUID(c["chunk_id"]),
                    document_id=uuid.UUID(c["document_id"]),
                    document_title=c["document_title"][:400],
                    file_name=c["file_name"][:255],
                    page=c["page"],
                    section=(c["section"] or None) and c["section"][:500],
                    excerpt=c["highlight"] or c["excerpt"][:1200],
                    valid=c["valid"],
                    support_score=c["support_score"],
                    used_in_answer=c["used_in_answer"],
                )
            )
        db.commit()
        db.refresh(assistant)
        finished = True
        yield sse("done", message_payload(assistant))
    except GeneratorExit:
        raise
    except Exception as e:  # noqa: BLE001
        log.exception("chat_turn_failed")
        db.rollback()
        if assistant is not None:
            a = db.get(Message, assistant.id)
            if a is not None:
                a.status, a.content = "failed", "".join(partial) or "The answer could not be generated."
                db.commit()
        finished = True
        yield sse(
            "error",
            {"message": "The answer could not be generated. Please try again.", "detail": type(e).__name__},
        )
    finally:
        if not finished and assistant is not None:  # client disconnected / cancelled
            try:
                db.rollback()
                a = db.get(Message, assistant.id)
                if a is not None and a.status == "streaming":
                    a.status = "cancelled"
                    a.content = "".join(partial)
                    db.commit()
            except Exception:  # noqa: BLE001
                log.warning("cancel_persist_failed", exc_info=True)
        db.close()
