"""Evaluation datasets, evaluation runs, run comparison, saved RAG configurations and experiments."""

from __future__ import annotations

import csv
import io
import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.config import GenerationConfig, RAGConfig, RetrievalConfig
from app.ai.evaluation.metrics import PRIMARY_METRICS
from app.ai.evaluation.runner import config_snapshot
from app.core.db import get_db
from app.core.deps import CurrentUser, get_current_user
from app.core.errors import AppError, Conflict, NotFound
from app.models import (
    Document,
    EvaluationDataset,
    EvaluationQuestion,
    EvaluationResult,
    EvaluationRun,
    Experiment,
    ExperimentConfig,
)
from app.schemas.core import Msg
from app.services import access
from app.services.audit import audit
from app.services.rag import effective_config

router = APIRouter(tags=["evaluation"])


# ------------------------------------------------------------------------------------- schemas
class DatasetIn(BaseModel):
    workspace_id: uuid.UUID
    knowledge_base_id: uuid.UUID
    name: str = Field(min_length=1, max_length=160)
    description: str = Field("", max_length=2000)


class DatasetUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=160)
    description: str | None = Field(None, max_length=2000)


class QuestionIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    expected_answer: str = Field("", max_length=4000)
    expected_document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    expected_chunk_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    expected_facts: list[str] = Field(default_factory=list, max_length=20)
    difficulty: Literal["easy", "medium", "hard"] = "medium"
    category: str = Field("general", max_length=60)


class ConfigIn(BaseModel):
    workspace_id: uuid.UUID
    name: str = Field(min_length=1, max_length=160)
    description: str = Field("", max_length=2000)
    retrieval: RetrievalConfig = Field(default_factory=RetrievalConfig)
    generation: GenerationConfig = Field(default_factory=GenerationConfig)
    use_llm_judge: bool = False


class RunIn(BaseModel):
    dataset_id: uuid.UUID
    name: str | None = Field(None, max_length=160)
    config_id: uuid.UUID | None = None
    retrieval: RetrievalConfig | None = None
    generation: GenerationConfig | None = None
    use_llm_judge: bool = False


class ExperimentIn(BaseModel):
    dataset_id: uuid.UUID
    name: str = Field(min_length=1, max_length=160)
    description: str = Field("", max_length=2000)
    config_ids: list[uuid.UUID] = Field(min_length=1, max_length=8)


# ------------------------------------------------------------------------------------- helpers
def _ds_out(db: Session, d: EvaluationDataset) -> dict:
    n = db.scalar(
        select(func.count()).select_from(EvaluationQuestion).where(EvaluationQuestion.dataset_id == d.id)
    )
    return {
        "id": str(d.id),
        "workspace_id": str(d.workspace_id),
        "knowledge_base_id": str(d.knowledge_base_id),
        "name": d.name,
        "description": d.description,
        "question_count": n,
        "created_at": d.created_at.isoformat(),
        "updated_at": d.updated_at.isoformat(),
    }


def _q_out(q: EvaluationQuestion) -> dict:
    return {
        "id": str(q.id),
        "question": q.question,
        "expected_answer": q.expected_answer,
        "expected_document_ids": [str(x) for x in q.expected_document_ids],
        "expected_chunk_ids": [str(x) for x in q.expected_chunk_ids],
        "expected_facts": q.expected_facts,
        "difficulty": q.difficulty,
        "category": q.category,
    }


def run_out(r: EvaluationRun) -> dict:
    return {
        "id": str(r.id),
        "dataset_id": str(r.dataset_id),
        "experiment_id": str(r.experiment_id) if r.experiment_id else None,
        "config_id": str(r.config_id) if r.config_id else None,
        "name": r.name,
        "status": r.status,
        "config": r.config,
        "metrics": r.metrics,
        "progress": r.progress,
        "question_count": r.question_count,
        "failure_count": r.failure_count,
        "error": r.error,
        "created_at": r.created_at.isoformat(),
        "started_at": r.started_at.isoformat() if r.started_at else None,
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
    }


def _validate_doc_ids(db: Session, ds: EvaluationDataset, ids: list[uuid.UUID]) -> None:
    if ids:
        n = db.scalar(
            select(func.count())
            .select_from(Document)
            .where(Document.id.in_(ids), Document.workspace_id == ds.workspace_id)
        )
        if n != len(set(ids)):
            raise NotFound("Expected document not found in this workspace")


def create_run(
    db: Session,
    cu: CurrentUser,
    ds: EvaluationDataset,
    name: str,
    rag: RAGConfig,
    judge: bool,
    config_id: uuid.UUID | None = None,
    experiment_id: uuid.UUID | None = None,
) -> EvaluationRun:
    snap = config_snapshot(db, ds, rag) | {"use_llm_judge": judge}
    run = EvaluationRun(
        workspace_id=ds.workspace_id,
        dataset_id=ds.id,
        experiment_id=experiment_id,
        config_id=config_id,
        name=name,
        status="queued",
        config=snap,
        created_by=cu.id,
    )
    db.add(run)
    db.flush()
    return run


def _enqueue(run_ids: list[uuid.UUID]) -> None:
    from app.workers.tasks import run_evaluation

    for rid in run_ids:
        run_evaluation.delay(str(rid))


# ------------------------------------------------------------------------------------- datasets
@router.get("/evaluations/datasets")
def list_datasets(
    workspace_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    access.require_role(db, cu, workspace_id, access.READ)
    rows = db.scalars(
        select(EvaluationDataset)
        .where(EvaluationDataset.workspace_id == workspace_id)
        .order_by(EvaluationDataset.updated_at.desc())
    ).all()
    return [_ds_out(db, d) for d in rows]


@router.post("/evaluations/datasets", status_code=201)
def create_dataset(
    body: DatasetIn, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    access.require_role(db, cu, body.workspace_id, access.WRITE)
    kb = access.get_kb(db, cu, body.knowledge_base_id)
    if kb.workspace_id != body.workspace_id:
        raise NotFound("Knowledge base not found")
    d = EvaluationDataset(
        workspace_id=body.workspace_id,
        knowledge_base_id=kb.id,
        name=body.name.strip(),
        description=body.description,
    )
    db.add(d)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise Conflict("A dataset with this name already exists.") from e
    return _ds_out(db, d)


@router.get("/evaluations/datasets/{ds_id}")
def get_dataset(ds_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    d = access.get_dataset(db, cu, ds_id)
    qs = db.scalars(
        select(EvaluationQuestion)
        .where(EvaluationQuestion.dataset_id == d.id)
        .order_by(EvaluationQuestion.created_at)
    ).all()
    return {**_ds_out(db, d), "questions": [_q_out(q) for q in qs]}


@router.patch("/evaluations/datasets/{ds_id}")
def update_dataset(
    ds_id: uuid.UUID,
    body: DatasetUpdate,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    d = access.get_dataset(db, cu, ds_id, access.WRITE)
    if body.name is not None:
        d.name = body.name.strip()
    if body.description is not None:
        d.description = body.description
    db.commit()
    return _ds_out(db, d)


@router.delete("/evaluations/datasets/{ds_id}", response_model=Msg)
def delete_dataset(
    ds_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    d = access.get_dataset(db, cu, ds_id, access.WRITE)
    db.delete(d)
    db.commit()
    return Msg(message="Dataset and its runs were deleted")


@router.post("/evaluations/datasets/{ds_id}/questions", status_code=201)
def add_question(
    ds_id: uuid.UUID,
    body: QuestionIn,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    d = access.get_dataset(db, cu, ds_id, access.WRITE)
    _validate_doc_ids(db, d, body.expected_document_ids)
    q = EvaluationQuestion(dataset_id=d.id, **body.model_dump())
    db.add(q)
    db.commit()
    return _q_out(q)


@router.patch("/evaluations/datasets/{ds_id}/questions/{q_id}")
def update_question(
    ds_id: uuid.UUID,
    q_id: uuid.UUID,
    body: QuestionIn,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    d = access.get_dataset(db, cu, ds_id, access.WRITE)
    q = db.get(EvaluationQuestion, q_id)
    if q is None or q.dataset_id != d.id:
        raise NotFound("Question not found")
    _validate_doc_ids(db, d, body.expected_document_ids)
    for k, v in body.model_dump().items():
        setattr(q, k, v)
    db.commit()
    return _q_out(q)


@router.delete("/evaluations/datasets/{ds_id}/questions/{q_id}", response_model=Msg)
def delete_question(
    ds_id: uuid.UUID,
    q_id: uuid.UUID,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    d = access.get_dataset(db, cu, ds_id, access.WRITE)
    db.execute(
        delete(EvaluationQuestion).where(EvaluationQuestion.id == q_id, EvaluationQuestion.dataset_id == d.id)
    )
    db.commit()
    return Msg(message="Question deleted")


@router.get("/evaluations/datasets/{ds_id}/export")
def export_dataset(
    ds_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    """Portable JSON: documents are referenced by file name so datasets can move between workspaces."""
    d = access.get_dataset(db, cu, ds_id)
    names = dict(
        db.execute(
            select(Document.id, Document.file_name).where(Document.workspace_id == d.workspace_id)
        ).all()
    )
    qs = db.scalars(
        select(EvaluationQuestion)
        .where(EvaluationQuestion.dataset_id == d.id)
        .order_by(EvaluationQuestion.created_at)
    ).all()
    body = {
        "format": "documind.eval.v1",
        "name": d.name,
        "description": d.description,
        "questions": [
            {
                "question": q.question,
                "expected_answer": q.expected_answer,
                "expected_sources": [names[x] for x in q.expected_document_ids if x in names],
                "expected_facts": q.expected_facts,
                "difficulty": q.difficulty,
                "category": q.category,
            }
            for q in qs
        ],
    }
    return PlainTextResponse(
        json.dumps(body, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="dataset-{d.id}.json"'},
    )


@router.post("/evaluations/datasets/{ds_id}/import")
def import_dataset(
    ds_id: uuid.UUID,
    file: UploadFile = File(...),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Import questions from JSON (documind.eval.v1) or CSV (question, expected_answer, expected_sources,
    expected_facts, difficulty, category; list cells separated by ';')."""
    d = access.get_dataset(db, cu, ds_id, access.WRITE)
    raw = file.file.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise AppError("Import file too large (2 MB max)", code="too_large", status=413)
    text_ = raw.decode("utf-8-sig", errors="replace")
    items: list[dict] = []
    try:
        if (file.filename or "").lower().endswith(".csv"):
            for row in csv.DictReader(io.StringIO(text_)):
                items.append(
                    {
                        "question": row.get("question", ""),
                        "expected_answer": row.get("expected_answer", ""),
                        "expected_sources": [
                            x.strip() for x in (row.get("expected_sources") or "").split(";") if x.strip()
                        ],
                        "expected_facts": [
                            x.strip() for x in (row.get("expected_facts") or "").split(";") if x.strip()
                        ],
                        "difficulty": row.get("difficulty") or "medium",
                        "category": row.get("category") or "general",
                    }
                )
        else:
            data = json.loads(text_)
            items = data["questions"] if isinstance(data, dict) else data
    except (json.JSONDecodeError, KeyError, TypeError, csv.Error) as e:
        raise AppError("Could not parse the import file.", code="invalid_import", status=422) from e
    by_name = {
        n.lower(): i
        for i, n in db.execute(
            select(Document.id, Document.file_name).where(
                Document.workspace_id == d.workspace_id, Document.knowledge_base_id == d.knowledge_base_id
            )
        ).all()
    }
    added, warnings = 0, []
    for n, it in enumerate(items[:1000], start=1):
        try:
            srcs = it.get("expected_sources") or []
            doc_ids = [by_name[s.lower()] for s in srcs if s.lower() in by_name]
            missing = [s for s in srcs if s.lower() not in by_name]
            if missing:
                warnings.append(f"Question {n}: unknown source file(s) {missing}")
            q = QuestionIn(
                question=it.get("question", ""),
                expected_answer=it.get("expected_answer", ""),
                expected_document_ids=doc_ids,
                expected_facts=it.get("expected_facts") or [],
                difficulty=it.get("difficulty", "medium"),
                category=it.get("category", "general"),
            )
        except (ValueError, TypeError, AttributeError) as e:
            warnings.append(f"Question {n} skipped: {str(e)[:120]}")
            continue
        db.add(EvaluationQuestion(dataset_id=d.id, **q.model_dump()))
        added += 1
    db.commit()
    return {"imported": added, "warnings": warnings[:50]}


# ------------------------------------------------------------------------------------- runs
@router.post("/evaluations/runs", status_code=201)
def start_run(body: RunIn, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    d = access.get_dataset(db, cu, body.dataset_id, access.WRITE)
    if not db.scalar(
        select(func.count()).select_from(EvaluationQuestion).where(EvaluationQuestion.dataset_id == d.id)
    ):
        raise AppError("Add questions to the dataset before running an evaluation.", code="empty_dataset")
    judge = body.use_llm_judge
    if body.config_id:
        cfg = access.get_config(db, cu, body.config_id)
        rag = RAGConfig(retrieval=cfg.config["retrieval"], generation=cfg.config["generation"])
        judge = judge or bool(cfg.config.get("use_llm_judge"))
        name = body.name or cfg.name
    else:
        base = effective_config(db, d.workspace_id, [d.knowledge_base_id])
        rag = RAGConfig(
            retrieval=body.retrieval or base.retrieval, generation=body.generation or base.generation
        )
        name = body.name or "Ad-hoc run"
    run = create_run(db, cu, d, name, rag, judge, body.config_id)
    audit(
        db,
        "evaluation.run",
        user_id=cu.id,
        workspace_id=d.workspace_id,
        resource_type="evaluation_run",
        resource_id=run.id,
    )
    db.commit()
    _enqueue([run.id])
    db.refresh(run)
    return run_out(run)


@router.get("/evaluations/runs")
def list_runs(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID | None = None,
    experiment_id: uuid.UUID | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.require_role(db, cu, workspace_id, access.READ)
    stmt = select(EvaluationRun).where(EvaluationRun.workspace_id == workspace_id)
    if dataset_id:
        stmt = stmt.where(EvaluationRun.dataset_id == dataset_id)
    if experiment_id:
        stmt = stmt.where(EvaluationRun.experiment_id == experiment_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(EvaluationRun.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {"total": total, "items": [run_out(r) for r in rows]}


@router.get("/evaluations/runs/{run_id}")
def get_run(run_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    r = access.get_run(db, cu, run_id)
    results = db.scalars(
        select(EvaluationResult).where(EvaluationResult.run_id == r.id).order_by(EvaluationResult.created_at)
    ).all()
    return {
        **run_out(r),
        "results": [
            {
                "id": str(x.id),
                "question_id": str(x.question_id) if x.question_id else None,
                "question": x.question,
                "answer": x.answer,
                "metrics": x.metrics,
                "latency_ms": x.latency_ms,
                "error": x.error,
                "retrieval_execution_id": str(x.retrieval_execution_id) if x.retrieval_execution_id else None,
                "retrieved_document_ids": [str(i) for i in x.retrieved_document_ids],
            }
            for x in results
        ],
    }


@router.post("/evaluations/runs/{run_id}/cancel", response_model=Msg)
def cancel_run(run_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    r = access.get_run(db, cu, run_id, access.WRITE)
    if r.status not in ("queued", "running"):
        raise AppError("Run already finished.", code="finished")
    r.status = "cancelled"
    db.commit()
    return Msg(message="Run cancelled")


@router.delete("/evaluations/runs/{run_id}", response_model=Msg)
def delete_run(run_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    r = access.get_run(db, cu, run_id, access.WRITE)
    db.delete(r)
    db.commit()
    return Msg(message="Run deleted")


@router.get("/evaluations/compare")
def compare_runs(
    run_ids: str = Query(..., max_length=2000),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ids = [uuid.UUID(x) for x in run_ids.split(",") if x.strip()][:8]
    if len(ids) < 2:
        raise AppError("Select at least two runs to compare.", code="too_few_runs", status=422)
    runs = [access.get_run(db, cu, i) for i in ids]
    metric_keys = sorted({k for r in runs for k in r.metrics if not k.endswith("__n")})
    per_q: dict[str, dict] = {}
    for r in runs:
        for res in db.scalars(select(EvaluationResult).where(EvaluationResult.run_id == r.id)):
            row = per_q.setdefault(res.question, {"question": res.question, "runs": {}})
            row["runs"][str(r.id)] = {"metrics": res.metrics, "answer": res.answer, "error": res.error}
    best = {}
    for k in metric_keys:
        vals = [(r.metrics.get(k), str(r.id)) for r in runs if isinstance(r.metrics.get(k), int | float)]
        if vals:
            lower_better = k.endswith("_ms") or k in (
                "unsupported_claims",
                "invalid_citations",
                "ungrounded_numbers",
            )
            best[k] = (min if lower_better else max)(vals)[1]
    return {
        "runs": [run_out(r) for r in runs],
        "metrics": metric_keys,
        "best": best,
        "config_diff": _config_diff([r.config for r in runs]),
        "questions": list(per_q.values()),
    }


def _config_diff(configs: list[dict]) -> dict:
    def flat(d: dict, p: str = "") -> dict:
        out = {}
        for k, v in (d or {}).items():
            if isinstance(v, dict):
                out.update(flat(v, f"{p}{k}."))
            else:
                out[f"{p}{k}"] = v
        return out

    flats = [flat(c) for c in configs]
    keys = sorted(set().union(*flats))
    return {
        k: [f.get(k) for f in flats]
        for k in keys
        if len({json.dumps(f.get(k), default=str) for f in flats}) > 1
    }


# ------------------------------------------------------------------------------------- configs & experiments
def _cfg_out(c: ExperimentConfig) -> dict:
    return {
        "id": str(c.id),
        "name": c.name,
        "description": c.description,
        "config": c.config,
        "created_at": c.created_at.isoformat(),
    }


@router.get("/experiments/configs")
def list_configs(
    workspace_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    access.require_role(db, cu, workspace_id, access.READ)
    return [
        _cfg_out(c)
        for c in db.scalars(
            select(ExperimentConfig)
            .where(ExperimentConfig.workspace_id == workspace_id)
            .order_by(ExperimentConfig.created_at)
        )
    ]


@router.post("/experiments/configs", status_code=201)
def save_config(body: ConfigIn, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    access.require_role(db, cu, body.workspace_id, access.WRITE)
    c = ExperimentConfig(
        workspace_id=body.workspace_id,
        name=body.name.strip(),
        description=body.description,
        config={
            "retrieval": body.retrieval.model_dump(),
            "generation": body.generation.model_dump(),
            "use_llm_judge": body.use_llm_judge,
        },
    )
    db.add(c)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise Conflict("A configuration with this name already exists.") from e
    return _cfg_out(c)


@router.delete("/experiments/configs/{cfg_id}", response_model=Msg)
def delete_config(
    cfg_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    c = access.get_config(db, cu, cfg_id, access.WRITE)
    db.delete(c)
    db.commit()
    return Msg(message="Configuration deleted")


def _exp_out(db: Session, e: Experiment) -> dict:
    runs = db.scalars(
        select(EvaluationRun).where(EvaluationRun.experiment_id == e.id).order_by(EvaluationRun.created_at)
    ).all()
    ranked = sorted(
        [r for r in runs if r.metrics.get("composite") is not None],
        key=lambda r: r.metrics["composite"],
        reverse=True,
    )
    return {
        "id": str(e.id),
        "name": e.name,
        "description": e.description,
        "dataset_id": str(e.dataset_id),
        "created_at": e.created_at.isoformat(),
        "runs": [run_out(r) for r in runs],
        "best_run_id": str(ranked[0].id) if ranked else None,
        "ranking_metric": "composite",
        "ranking_components": PRIMARY_METRICS,
        "status": "running" if any(r.status in ("queued", "running") for r in runs) else "completed",
    }


@router.get("/experiments")
def list_experiments(
    workspace_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    access.require_role(db, cu, workspace_id, access.READ)
    return [
        _exp_out(db, e)
        for e in db.scalars(
            select(Experiment)
            .where(Experiment.workspace_id == workspace_id)
            .order_by(Experiment.created_at.desc())
        )
    ]


@router.post("/experiments", status_code=201)
def create_experiment(
    body: ExperimentIn, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    d = access.get_dataset(db, cu, body.dataset_id, access.WRITE)
    if not db.scalar(
        select(func.count()).select_from(EvaluationQuestion).where(EvaluationQuestion.dataset_id == d.id)
    ):
        raise AppError("Add questions to the dataset first.", code="empty_dataset")
    configs = [access.get_config(db, cu, c) for c in body.config_ids]
    if any(c.workspace_id != d.workspace_id for c in configs):
        raise NotFound("Configuration not found")
    e = Experiment(
        workspace_id=d.workspace_id, dataset_id=d.id, name=body.name.strip(), description=body.description
    )
    db.add(e)
    db.flush()
    runs = [
        create_run(
            db,
            cu,
            d,
            c.name,
            RAGConfig(retrieval=c.config["retrieval"], generation=c.config["generation"]),
            bool(c.config.get("use_llm_judge")),
            c.id,
            e.id,
        )
        for c in configs
    ]
    audit(
        db,
        "experiment.create",
        user_id=cu.id,
        workspace_id=d.workspace_id,
        resource_type="experiment",
        resource_id=e.id,
    )
    db.commit()
    _enqueue([r.id for r in runs])
    return _exp_out(db, e)


@router.get("/experiments/{exp_id}")
def get_experiment(
    exp_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    return _exp_out(db, access.get_experiment(db, cu, exp_id))


@router.delete("/experiments/{exp_id}", response_model=Msg)
def delete_experiment(
    exp_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    e = access.get_experiment(db, cu, exp_id, access.WRITE)
    db.delete(e)
    db.commit()
    return Msg(message="Experiment deleted")
