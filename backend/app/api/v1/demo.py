"""Optional demo mode: loads a clearly-labelled fictional corpus, evaluation dataset and saved configs."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.config import ChunkingConfig, GenerationConfig, RetrievalConfig
from app.core.config import get_settings
from app.core.db import get_db
from app.core.deps import CurrentUser, get_current_user
from app.core.errors import AppError, Conflict
from app.models import Document, EvaluationDataset, EvaluationQuestion, ExperimentConfig, KnowledgeBase
from app.schemas.core import Msg
from app.services import access
from app.services import documents as doc_svc
from app.services.audit import audit
from app.services.storage import get_storage

router = APIRouter(prefix="/demo", tags=["demo"])
DEMO_KB = "Northwind Robotics (demo, fictional)"


class DemoIn(BaseModel):
    workspace_id: uuid.UUID


@router.get("/status")
def status(
    workspace_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    access.require_role(db, cu, workspace_id, access.READ)
    kb = db.scalar(
        select(KnowledgeBase).where(KnowledgeBase.workspace_id == workspace_id, KnowledgeBase.is_demo)
    )
    docs = (
        db.scalar(select(func.count()).select_from(Document).where(Document.knowledge_base_id == kb.id))
        if kb
        else 0
    )
    return {
        "enabled": get_settings().demo_mode_enabled,
        "loaded": kb is not None,
        "knowledge_base_id": str(kb.id) if kb else None,
        "documents": docs,
    }


@router.post("/load")
def load(body: DemoIn, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not get_settings().demo_mode_enabled:
        raise AppError("Demo mode is disabled on this deployment.", code="demo_disabled", status=403)
    access.require_role(db, cu, body.workspace_id, access.WRITE)
    if db.scalar(
        select(KnowledgeBase).where(KnowledgeBase.workspace_id == body.workspace_id, KnowledgeBase.is_demo)
    ):
        raise Conflict("Demo data is already loaded in this workspace.")
    from app.ai.embeddings.providers import default_embedding
    from app.demo.generate import DEMO_EVAL_QUESTIONS, demo_files

    provider, model, dim = default_embedding()
    kb = KnowledgeBase(
        workspace_id=body.workspace_id,
        name=DEMO_KB,
        is_demo=True,
        description="Fictional company documents for exploring DocuMind AI. All content is invented.",
        instructions="All demo documents are fictional. Prefer the most recent document when versions conflict.",
        embedding_provider=provider,
        embedding_model=model,
        embedding_dim=dim,
        chunking_config=ChunkingConfig().model_dump(),
        retrieval_config=RetrievalConfig().model_dump(),
        created_by=cu.id,
    )
    db.add(kb)
    db.flush()
    jobs, name_to_id = [], {}
    for name, data in demo_files():
        doc, job = doc_svc.upload(db, kb, cu.id, name, data, is_demo=True, tags={"demo": "true"})
        jobs.append(job)
        name_to_id[name] = doc.id
    ds = EvaluationDataset(
        workspace_id=body.workspace_id,
        knowledge_base_id=kb.id,
        name="Northwind demo questions",
        description="Fictional Q&A pairs with expected sources and facts (demo data).",
    )
    db.add(ds)
    db.flush()
    for q in DEMO_EVAL_QUESTIONS:
        db.add(
            EvaluationQuestion(
                dataset_id=ds.id,
                question=q["question"],
                expected_answer=q["expected_answer"],
                expected_document_ids=[name_to_id[f] for f in q["expected_files"]],
                expected_facts=q["expected_facts"],
                difficulty=q["difficulty"],
                category=q["category"],
            )
        )
    presets = [
        ("Demo: hybrid + rerank + MMR", RetrievalConfig()),
        ("Demo: dense only, no rerank", RetrievalConfig(method="dense", rerank=False, use_mmr=False)),
        ("Demo: keyword only", RetrievalConfig(method="sparse", rerank=False, use_mmr=False)),
    ]
    for name, rc in presets:
        if not db.scalar(
            select(ExperimentConfig).where(
                ExperimentConfig.workspace_id == body.workspace_id, ExperimentConfig.name == name
            )
        ):
            db.add(
                ExperimentConfig(
                    workspace_id=body.workspace_id,
                    name=name,
                    description="Demo preset",
                    config={
                        "retrieval": rc.model_dump(),
                        "generation": GenerationConfig().model_dump(),
                        "use_llm_judge": False,
                    },
                )
            )
    audit(db, "demo.load", user_id=cu.id, workspace_id=body.workspace_id)
    db.commit()
    for j in jobs:
        doc_svc.enqueue(db, j)
    return {"knowledge_base_id": str(kb.id), "dataset_id": str(ds.id), "documents": len(jobs)}


@router.delete("", response_model=Msg)
def remove(
    workspace_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    access.require_role(db, cu, workspace_id, access.WRITE)
    kbs = db.scalars(
        select(KnowledgeBase).where(KnowledgeBase.workspace_id == workspace_id, KnowledgeBase.is_demo)
    ).all()
    if not kbs:
        raise AppError("No demo data is loaded.", code="not_loaded")
    prefixes = []
    for kb in kbs:
        prefixes += doc_svc.delete_kb_contents(db, kb)
        db.delete(kb)
    for c in db.scalars(
        select(ExperimentConfig).where(
            ExperimentConfig.workspace_id == workspace_id, ExperimentConfig.name.like("Demo: %")
        )
    ):
        db.delete(c)
    audit(db, "demo.remove", user_id=cu.id, workspace_id=workspace_id)
    db.commit()
    for p in prefixes:
        get_storage().delete_prefix(p)
    return Msg(message="Demo data removed")
