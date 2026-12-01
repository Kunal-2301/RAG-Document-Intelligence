"""Shared RAG orchestration used by chat, evaluation, reports and agents."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.config import GenerationConfig, RAGConfig, RetrievalConfig, SearchFilters
from app.ai.embeddings.providers import get_embedder
from app.ai.generation.answer import (
    INSUFFICIENT_TEXT,
    build_messages,
    extractive_answer,
    final_evidence_quality,
    validate_citations,
)
from app.ai.providers.llm import BaseLLM, LLMError, get_llm, parse_json_object
from app.ai.retrieval.engine import RetrievalEngine, RetrievalOutcome, Source
from app.models import KnowledgeBase, RetrievalExecution, Workspace

log = logging.getLogger("documind.rag")


def effective_config(
    db: Session, workspace_id: uuid.UUID, kb_ids: list[uuid.UUID], override: dict | None = None
) -> RAGConfig:
    """Precedence: request override > first KB retrieval config > workspace AI defaults > built-in defaults."""
    ws = db.get(Workspace, workspace_id)
    ws_ai = (ws.settings or {}).get("ai", {}) if ws else {}
    retrieval: dict[str, Any] = {}
    if kb_ids:
        kb = db.get(KnowledgeBase, kb_ids[0])
        if kb is not None:
            retrieval.update(kb.retrieval_config or {})
    generation = {k: v for k, v in ws_ai.items() if k in GenerationConfig.model_fields}
    override = override or {}
    retrieval.update(override.get("retrieval") or {})
    generation.update(override.get("generation") or {})
    return RAGConfig(retrieval=RetrievalConfig(**retrieval), generation=GenerationConfig(**generation))


def kb_instructions(db: Session, kb_ids: list[uuid.UUID]) -> str:
    kbs = db.scalars(select(KnowledgeBase).where(KnowledgeBase.id.in_(kb_ids))).all() if kb_ids else []
    parts = [f"[{kb.name}] {kb.instructions.strip()}" for kb in kbs if kb.instructions.strip()]
    return "\n".join(parts)


def embed_fn_for(db: Session, kb_ids: list[uuid.UUID]):
    kb = db.get(KnowledgeBase, kb_ids[0]) if kb_ids else None
    if kb is None:
        return None
    emb = get_embedder(kb.embedding_provider, kb.embedding_model, kb.embedding_dim)
    return emb.embed_documents


@dataclass
class AnswerResult:
    answer: str
    mode: str  # llm | extractive
    model: str | None
    outcome: RetrievalOutcome
    validation: dict
    evidence_quality: str
    evidence_details: dict
    citations: list[dict]
    timings: dict = field(default_factory=dict)
    verification: dict | None = None
    notice: str | None = None


def citations_from(sources: list[Source], validation_report) -> list[dict]:
    checks = validation_report.citations if validation_report else {}
    out = []
    for s in sources:
        chk = checks.get(s.marker)
        out.append(
            {
                "marker": s.marker,
                "chunk_id": s.chunk_id,
                "document_id": s.document_id,
                "document_title": s.title,
                "file_name": s.file_name,
                "file_type": s.file_type,
                "page": s.page,
                "section": s.section,
                "excerpt": s.content[:1500],
                "highlight": chk.highlight if chk else "",
                "valid": chk.valid if chk else True,
                "support_score": round(chk.support, 3) if chk else None,
                "used_in_answer": chk is not None,
                "relevance": s.relevance,
                "location": s.location,
                "injection_flags": s.injection_flags,
            }
        )
    return out


class RAGRunner:
    """Retrieval + generation + validation. `stream()` yields SSE-ready events; `answer()` is the blocking form."""

    def __init__(
        self,
        db: Session,
        workspace_id: uuid.UUID,
        kb_ids: list[uuid.UUID],
        cfg: RAGConfig,
        doc_ids: list[uuid.UUID] | None = None,
        filters: SearchFilters | None = None,
        user_id: uuid.UUID | None = None,
        source: str = "chat",
    ) -> None:
        self.db, self.ws, self.kb_ids, self.cfg = db, workspace_id, kb_ids, cfg
        self.doc_ids, self.filters, self.user_id, self.source = doc_ids or [], filters, user_id, source
        self.llm: BaseLLM | None = get_llm(cfg.generation.provider, cfg.generation.model)

    def stream(
        self, question: str, history: list[dict] | None = None, style: str | None = None
    ) -> Iterator[dict]:
        history = history or []
        gen = self.cfg.generation
        style = style or gen.answer_style
        t0 = time.perf_counter()
        yield {"event": "status", "data": {"stage": "retrieving"}}
        engine = RetrievalEngine(
            self.db, self.ws, self.kb_ids, self.cfg.retrieval, self.filters, self.doc_ids, self.llm
        )
        outcome = engine.retrieve(question, history=history, user_id=self.user_id, source=self.source)
        self.db.commit()
        yield {
            "event": "retrieval",
            "data": {
                "execution_id": str(outcome.execution_id),
                "evidence_level": outcome.evidence_level,
                "standalone_query": outcome.standalone_query,
                "sources": citations_from(outcome.sources, None),
            },
        }
        mode = "llm" if self.llm is not None else "extractive"
        notice = None
        t_gen = time.perf_counter()
        text = ""
        if self.llm is not None and outcome.sources:
            yield {"event": "status", "data": {"stage": "generating", "model": self.llm.model}}
            msgs = build_messages(
                question,
                outcome.sources,
                style,
                kb_instructions(self.db, self.kb_ids),
                history,
                outcome.evidence_level,
            )
            parts: list[str] = []
            try:
                if style == "json":
                    r = self.llm.complete(
                        msgs, temperature=gen.temperature, max_tokens=gen.max_tokens, json_mode=True
                    )
                    text = _render_json_answer(r.text)
                    yield {"event": "token", "data": {"text": text}}
                else:
                    for piece in self.llm.stream(
                        msgs, temperature=gen.temperature, max_tokens=gen.max_tokens
                    ):
                        parts.append(piece)
                        yield {"event": "token", "data": {"text": piece}}
                    text = "".join(parts)
            except LLMError as e:
                log.warning("generation_failed_falling_back", extra={"error": str(e)})
                notice = f"The language model failed ({e}). Showing an extractive answer instead."
                mode = "extractive"
                if parts:
                    yield {"event": "reset", "data": {}}
                text = ""
        elif self.llm is not None:
            text = INSUFFICIENT_TEXT
            yield {"event": "token", "data": {"text": text}}
        if mode == "extractive":
            text = extractive_answer(
                question, outcome.sources, outcome.evidence_level, self.cfg.retrieval.min_relevance
            )
            yield {"event": "token", "data": {"text": text}}
        gen_ms = int((time.perf_counter() - t_gen) * 1000)

        yield {"event": "status", "data": {"stage": "validating"}}
        t_val = time.perf_counter()
        embed = embed_fn_for(self.db, self.kb_ids)
        verification = None
        if mode == "llm" and gen.verify_answer:
            from app.ai.agents.verification import verify

            vs = verify(question, text, outcome.sources, self.llm, embed, use_judge=True)
            report = validate_citations(text, outcome.sources, embed)
            verification = {
                "recommendation": vs.get("recommendation"),
                "reasons": vs.get("reasons", []),
                "judge": vs.get("judge"),
            }
        else:
            report = validate_citations(text, outcome.sources, embed)
        val_ms = int((time.perf_counter() - t_val) * 1000)
        level, details = final_evidence_quality(outcome.evidence_level, report, mode)
        if verification and verification["recommendation"] == "regenerate" and level != "insufficient":
            level = "weak"
            details["reason"] = "verification recommended regeneration"
        citations = citations_from(outcome.sources, report)
        timings = {
            **outcome.timings,
            "generation_ms": gen_ms,
            "validation_ms": val_ms,
            "total_ms": int((time.perf_counter() - t0) * 1000),
        }
        if self.llm is not None and self.llm.last_usage:
            u = self.llm.last_usage
            timings["llm_input_tokens"], timings["llm_output_tokens"] = u.input_tokens, u.output_tokens

        ex = self.db.get(RetrievalExecution, outcome.execution_id) if outcome.execution_id else None
        if ex is not None:
            ex.stages = {
                **ex.stages,
                "generation": {
                    "mode": mode,
                    "model": self.llm.model if self.llm and mode == "llm" else None,
                    "provider": self.llm.provider if self.llm and mode == "llm" else None,
                    "style": style,
                    "temperature": gen.temperature,
                    "max_tokens": gen.max_tokens,
                    "notice": notice,
                    "prompt": {
                        "system_prompt": "evidence-grounded v1 (see docs/RAG.md)",
                        "history_turns": min(len(history), 6),
                        "sources": len(outcome.sources),
                    },
                },
                "citation_validation": report.as_dict(),
                "verification": verification,
                "evidence": {"level": level, **details},
            }
            ex.timings = timings
            ex.model = self.llm.model if self.llm and mode == "llm" else "extractive"
        self.db.commit()
        result = AnswerResult(
            report.answer or text,
            mode,
            self.llm.model if self.llm and mode == "llm" else None,
            outcome,
            report.as_dict(),
            level,
            details,
            citations,
            timings,
            verification,
            notice,
        )
        yield {"event": "result", "data": result}

    def answer(
        self, question: str, history: list[dict] | None = None, style: str | None = None
    ) -> AnswerResult:
        result = None
        for ev in self.stream(question, history, style):
            if ev["event"] == "result":
                result = ev["data"]
        assert result is not None
        return result


def _render_json_answer(raw: str) -> str:
    try:
        data = parse_json_object(raw)
        if not isinstance(data, dict) or "answer" not in data:
            raise ValueError
        out = str(data["answer"]).strip()
        pts = [str(p) for p in data.get("key_points") or []]
        if pts:
            out += "\n\n" + "\n".join(f"- {p}" for p in pts)
        return out
    except ValueError:
        return raw
