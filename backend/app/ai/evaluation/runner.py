"""Evaluation run executor: runs every dataset question through the full RAG pipeline with the run's
frozen configuration, computes per-question metrics, and aggregates them."""

from __future__ import annotations

import logging
import time
import uuid

from sqlalchemy import select

from app.ai.config import RAGConfig
from app.ai.evaluation.metrics import (
    Gold,
    Retrieved,
    aggregate,
    answer_metrics,
    composite,
    is_relevant,
    llm_judge,
    retrieval_metrics,
)
from app.ai.providers.llm import UsageContext, usage_ctx
from app.ai.text import truncate
from app.core.db import SessionLocal, session_scope
from app.models import EvaluationDataset, EvaluationQuestion, EvaluationResult, EvaluationRun, KnowledgeBase
from app.models.base import utcnow
from app.services.rag import RAGRunner, embed_fn_for

log = logging.getLogger("documind.eval")


def config_snapshot(db, dataset: EvaluationDataset, rag: RAGConfig) -> dict:
    from app.ai.providers.llm import get_llm
    from app.core.config import get_settings

    kb = db.get(KnowledgeBase, dataset.knowledge_base_id)
    llm = get_llm(rag.generation.provider, rag.generation.model)
    s = get_settings()
    return {
        "retrieval": rag.retrieval.model_dump(),
        "generation": rag.generation.model_dump(),
        "knowledge_base_id": str(kb.id),
        "chunking": kb.chunking_config,
        "embedding": {
            "provider": kb.embedding_provider,
            "model": kb.embedding_model,
            "dim": kb.embedding_dim,
        },
        "reranker": {"provider": s.reranker_provider, "model": s.reranker_model}
        if rag.retrieval.rerank
        else None,
        "answer_model": f"{llm.provider}:{llm.model}" if llm else "extractive",
    }


def execute_evaluation(run_id: uuid.UUID) -> None:
    with session_scope() as db:
        run = db.get(EvaluationRun, run_id)
        if run is None or run.status != "queued":
            return
        run.status, run.started_at = "running", utcnow()
        ds = db.get(EvaluationDataset, run.dataset_id)
        qs = db.scalars(
            select(EvaluationQuestion)
            .where(EvaluationQuestion.dataset_id == ds.id)
            .order_by(EvaluationQuestion.created_at)
        ).all()
        snapshot = {
            "ws": run.workspace_id,
            "user": run.created_by,
            "kb": ds.knowledge_base_id,
            "config": dict(run.config),
            "questions": [
                (
                    q.id,
                    q.question,
                    q.expected_answer,
                    [str(x) for x in q.expected_document_ids],
                    [str(x) for x in q.expected_chunk_ids],
                    list(q.expected_facts),
                )
                for q in qs
            ],
        }
        run.question_count = len(qs)
    usage_ctx.set(UsageContext(snapshot["ws"], snapshot["user"], "evaluation"))
    cfg_d = snapshot["config"]
    rag = RAGConfig(retrieval=cfg_d["retrieval"], generation=cfg_d["generation"])
    use_judge = bool(cfg_d.get("use_llm_judge"))
    db = SessionLocal()
    rows: list[dict] = []
    failures = 0
    t_run = time.perf_counter()
    try:
        embed = embed_fn_for(db, [snapshot["kb"]])
        runner = RAGRunner(db, snapshot["ws"], [snapshot["kb"]], rag, user_id=snapshot["user"], source="eval")
        for i, (qid, question, exp_answer, exp_docs, exp_chunks, facts) in enumerate(snapshot["questions"]):
            r = db.get(EvaluationRun, run_id)
            db.refresh(r)
            if r.status == "cancelled":
                break
            t0 = time.perf_counter()
            gold = Gold(set(exp_chunks), set(exp_docs), facts, exp_answer)
            try:
                res = runner.answer(question)
                ranked = [
                    Retrieved(str(c.chunk_id), str(c.document_id), c.content) for c in res.outcome.candidates
                ]
                m = retrieval_metrics(ranked, gold)
                relevant = {x.chunk_id for x in ranked if is_relevant(x, gold)}
                m.update(
                    answer_metrics(
                        question,
                        res.answer,
                        res.outcome.sources,
                        gold,
                        relevant,
                        embed,
                        rag.retrieval.min_relevance,
                    )
                )
                if use_judge and runner.llm is not None:
                    m.update(llm_judge(runner.llm, question, res.answer, res.outcome.sources, exp_answer))
                m["latency_ms"] = float(int((time.perf_counter() - t0) * 1000))
                m["retrieval_ms"] = float(res.outcome.timings.get("retrieval_total_ms", 0))
                db.add(
                    EvaluationResult(
                        run_id=run_id,
                        question_id=qid,
                        question=question,
                        retrieved_chunk_ids=[uuid.UUID(s.chunk_id) for s in res.outcome.sources],
                        retrieved_document_ids=list(
                            dict.fromkeys(uuid.UUID(s.document_id) for s in res.outcome.sources)
                        ),
                        answer=res.answer,
                        metrics=m,
                        retrieval_execution_id=res.outcome.execution_id,
                        latency_ms=int(m["latency_ms"]),
                    )
                )
                rows.append(m)
            except Exception as e:  # noqa: BLE001 - one bad question must not sink the run
                log.exception("eval_question_failed")
                db.rollback()
                failures += 1
                db.add(
                    EvaluationResult(
                        run_id=run_id,
                        question_id=qid,
                        question=question,
                        error=f"{type(e).__name__}: {truncate(str(e), 300)}",
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        metrics={},
                    )
                )
            r = db.get(EvaluationRun, run_id)
            r.progress = round((i + 1) / max(1, len(snapshot["questions"])), 3)
            r.failure_count = failures
            db.commit()
        r = db.get(EvaluationRun, run_id)
        agg = aggregate(rows)
        agg["composite"] = composite(agg)
        agg["total_ms"] = int((time.perf_counter() - t_run) * 1000)
        r.metrics = agg
        if r.status != "cancelled":
            r.status = "completed" if rows or not snapshot["questions"] else "failed"
            if not rows and snapshot["questions"]:
                r.error = "Every question failed; see per-question errors."
        r.finished_at = utcnow()
        db.commit()
    except Exception as e:  # noqa: BLE001
        log.exception("eval_run_failed")
        db.rollback()
        r = db.get(EvaluationRun, run_id)
        if r is not None:
            r.status, r.error, r.finished_at = (
                "failed",
                f"{type(e).__name__}: {truncate(str(e), 300)}",
                utcnow(),
            )
            db.commit()
    finally:
        db.close()
