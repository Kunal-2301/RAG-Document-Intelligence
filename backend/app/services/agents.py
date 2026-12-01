"""Agent run lifecycle: create → (Celery) execute graph node-by-node with persisted steps/checkpoints,
cancellation and a wall-clock deadline → completed | failed | cancelled | awaiting_approval."""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from app.ai.agents.workflows import BUILDERS, AgentContext
from app.ai.providers.llm import UsageContext, get_llm, usage_ctx
from app.ai.text import truncate
from app.core.db import SessionLocal, session_scope
from app.models import AgentRun
from app.models.base import utcnow
from app.services.rag import effective_config, embed_fn_for

log = logging.getLogger("documind.agents")
DEADLINE_SECONDS = 15 * 60


class RunCancelled(Exception):
    pass


def _summarise_update(node: str, delta: dict) -> dict[str, Any]:
    info: dict[str, Any] = {"node": node, "at": utcnow().isoformat()}
    for k, v in (delta or {}).items():
        if isinstance(v, list):
            info[k] = f"{len(v)} item(s)"
        elif isinstance(v, str):
            info[k] = truncate(v, 160)
        elif isinstance(v, bool | int | float) or v is None:
            info[k] = v
    return info


def execute_run(run_id: uuid.UUID) -> None:
    with session_scope() as db:
        run = db.get(AgentRun, run_id)
        if run is None or run.status not in ("queued",):
            return
        if run.cancel_requested:
            run.status, run.finished_at = "cancelled", utcnow()
            return
        run.status = "running"
        snapshot = {
            "kind": run.kind,
            "ws": run.workspace_id,
            "user": run.user_id,
            "input": dict(run.input),
            "state": dict(run.state or {}),
        }
    inp = snapshot["input"]
    usage_ctx.set(UsageContext(snapshot["ws"], snapshot["user"], f"agent:{snapshot['kind']}"))
    db = SessionLocal()
    steps: list[dict] = []
    t0 = time.monotonic()
    try:
        kb_ids = [uuid.UUID(k) for k in inp.get("knowledge_base_ids", [])]
        doc_ids = [uuid.UUID(d) for d in inp.get("document_ids", [])]
        cfg = effective_config(db, snapshot["ws"], kb_ids, inp.get("config"))
        llm = get_llm(cfg.generation.provider, cfg.generation.model)
        ctx = AgentContext(
            db=db,
            workspace_id=snapshot["ws"],
            user_id=snapshot["user"],
            kb_ids=kb_ids,
            doc_ids=doc_ids,
            llm=llm,
            embed=embed_fn_for(db, kb_ids),
            cfg=cfg,
            log=lambda m: steps.append(
                {"node": "log", "message": truncate(m, 200), "at": utcnow().isoformat()}
            ),
        )
        graph = BUILDERS[snapshot["kind"]](ctx)
        state: dict[str, Any] = {**inp.get("params", {}), **snapshot["state"]}
        for update in graph.stream(state, stream_mode="updates"):
            for node, delta in update.items():
                state.update(delta or {})
                steps.append(_summarise_update(node, delta or {}))
                _checkpoint(run_id, steps, state)
            if time.monotonic() - t0 > DEADLINE_SECONDS:
                raise TimeoutError(f"workflow exceeded {DEADLINE_SECONDS // 60} minute limit")
        with session_scope() as s:
            run = s.get(AgentRun, run_id)
            if state.get("awaiting_approval") and not state.get("approved"):
                run.status = "awaiting_approval"
                run.output = {
                    "sub_questions": state.get("sub_questions", []),
                    "objective": state.get("objective"),
                }
            else:
                run.status = "completed"
                run.output = state.get("output", {})
                run.finished_at = utcnow()
            run.steps = steps
            run.state = _jsonable(state)
    except RunCancelled:
        _finish(run_id, "cancelled", None, steps)
    except Exception as e:  # noqa: BLE001
        log.exception("agent_run_failed", extra={"run_id": str(run_id)})
        _finish(run_id, "failed", f"{type(e).__name__}: {truncate(str(e), 300)}", steps)
    finally:
        db.close()


def _jsonable(state: dict) -> dict:
    import json

    out = {}
    for k, v in state.items():
        try:
            json.dumps(v, default=str)
            out[k] = v
        except (TypeError, ValueError):
            continue
    return out


def _checkpoint(run_id: uuid.UUID, steps: list[dict], state: dict) -> None:
    with session_scope() as s:
        run = s.get(AgentRun, run_id)
        if run is None:
            raise RunCancelled()
        s.refresh(run)
        if run.cancel_requested:
            raise RunCancelled()
        run.steps = list(steps)
        run.state = _jsonable({k: v for k, v in state.items() if k not in ("chunks", "docs")})


def _finish(run_id: uuid.UUID, status: str, error: str | None, steps: list[dict]) -> None:
    with session_scope() as s:
        run = s.get(AgentRun, run_id)
        if run is not None:
            run.status, run.error, run.finished_at, run.steps = status, error, utcnow(), steps


def enqueue_run(run: AgentRun) -> None:
    from app.workers.tasks import run_agent

    run_agent.delay(str(run.id))
