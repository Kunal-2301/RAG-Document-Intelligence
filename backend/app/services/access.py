"""Central authorization: every resource lookup goes through here so tenant isolation is enforced in
one place. Non-members get 404 (not 403) so resource existence is not leaked (IDOR protection)."""

from __future__ import annotations

import uuid
from typing import TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser
from app.core.errors import Forbidden, NotFound
from app.models import (
    ROLE_RANK,
    AgentRun,
    Conversation,
    Document,
    EvaluationDataset,
    EvaluationRun,
    Experiment,
    ExperimentConfig,
    KnowledgeBase,
    Report,
    RetrievalExecution,
    Role,
    WorkspaceMember,
)

T = TypeVar("T")

READ = Role.VIEWER
WRITE = Role.MEMBER
MANAGE = Role.ADMIN
OWN = Role.OWNER


def membership(db: Session, user_id: uuid.UUID, workspace_id: uuid.UUID) -> WorkspaceMember | None:
    return db.get(WorkspaceMember, (workspace_id, user_id))


def require_role(db: Session, cu: CurrentUser, workspace_id: uuid.UUID, min_role: Role = READ) -> Role:
    m = membership(db, cu.id, workspace_id)
    if m is None:
        raise NotFound("Workspace not found")
    role = Role(m.role)
    if ROLE_RANK[role] < ROLE_RANK[min_role]:
        raise Forbidden(f"This action requires the '{min_role.value}' role or higher")
    return role


def user_workspace_ids(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    return list(db.scalars(select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user_id)))


def _load(db: Session, cu: CurrentUser, model: type[T], obj_id: uuid.UUID, min_role: Role, label: str) -> T:
    obj = db.get(model, obj_id)
    if obj is None:
        raise NotFound(f"{label} not found")
    try:
        require_role(db, cu, obj.workspace_id, min_role)  # type: ignore[attr-defined]
    except NotFound as e:
        raise NotFound(f"{label} not found") from e
    return obj


def get_kb(db: Session, cu: CurrentUser, kb_id: uuid.UUID, min_role: Role = READ) -> KnowledgeBase:
    return _load(db, cu, KnowledgeBase, kb_id, min_role, "Knowledge base")


def get_document(db: Session, cu: CurrentUser, doc_id: uuid.UUID, min_role: Role = READ) -> Document:
    return _load(db, cu, Document, doc_id, min_role, "Document")


def get_conversation(db: Session, cu: CurrentUser, conv_id: uuid.UUID) -> Conversation:
    conv = _load(db, cu, Conversation, conv_id, READ, "Conversation")
    if conv.user_id != cu.id:  # conversations are private to their author
        raise NotFound("Conversation not found")
    return conv


def get_execution(db: Session, cu: CurrentUser, exec_id: uuid.UUID) -> RetrievalExecution:
    return _load(db, cu, RetrievalExecution, exec_id, READ, "Retrieval execution")


def get_dataset(db: Session, cu: CurrentUser, ds_id: uuid.UUID, min_role: Role = READ) -> EvaluationDataset:
    return _load(db, cu, EvaluationDataset, ds_id, min_role, "Dataset")


def get_run(db: Session, cu: CurrentUser, run_id: uuid.UUID, min_role: Role = READ) -> EvaluationRun:
    return _load(db, cu, EvaluationRun, run_id, min_role, "Evaluation run")


def get_experiment(db: Session, cu: CurrentUser, exp_id: uuid.UUID, min_role: Role = READ) -> Experiment:
    return _load(db, cu, Experiment, exp_id, min_role, "Experiment")


def get_config(db: Session, cu: CurrentUser, cfg_id: uuid.UUID, min_role: Role = READ) -> ExperimentConfig:
    return _load(db, cu, ExperimentConfig, cfg_id, min_role, "Configuration")


def get_report(db: Session, cu: CurrentUser, report_id: uuid.UUID, min_role: Role = READ) -> Report:
    return _load(db, cu, Report, report_id, min_role, "Report")


def get_agent_run(db: Session, cu: CurrentUser, run_id: uuid.UUID, min_role: Role = READ) -> AgentRun:
    return _load(db, cu, AgentRun, run_id, min_role, "Workflow run")


def resolve_scope(
    db: Session,
    cu: CurrentUser,
    workspace_id: uuid.UUID,
    kb_ids: list[uuid.UUID] | None,
    doc_ids: list[uuid.UUID] | None,
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """Validate that every KB / document in a retrieval scope belongs to the caller's workspace."""
    require_role(db, cu, workspace_id, READ)
    kb_ids = list(dict.fromkeys(kb_ids or []))
    doc_ids = list(dict.fromkeys(doc_ids or []))
    if kb_ids:
        found = set(
            db.scalars(
                select(KnowledgeBase.id).where(
                    KnowledgeBase.id.in_(kb_ids), KnowledgeBase.workspace_id == workspace_id
                )
            )
        )
        if found != set(kb_ids):
            raise NotFound("Knowledge base not found")
    if doc_ids:
        rows = db.execute(
            select(Document.id, Document.knowledge_base_id).where(
                Document.id.in_(doc_ids), Document.workspace_id == workspace_id
            )
        ).all()
        if len(rows) != len(doc_ids):
            raise NotFound("Document not found")
        for _, kb in rows:
            if kb not in kb_ids:
                kb_ids.append(kb)
    if not kb_ids:
        kb_ids = list(
            db.scalars(
                select(KnowledgeBase.id).where(
                    KnowledgeBase.workspace_id == workspace_id, KnowledgeBase.status == "active"
                )
            )
        )
    return kb_ids, doc_ids
