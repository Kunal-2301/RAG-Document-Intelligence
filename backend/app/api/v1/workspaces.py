from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.config import GenerationConfig
from app.core.db import get_db
from app.core.deps import CurrentUser, client_ip, get_current_user
from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.models import (
    AuditLog,
    Conversation,
    Document,
    KnowledgeBase,
    Message,
    Role,
    User,
    Workspace,
    WorkspaceMember,
)
from app.schemas.core import (
    MemberIn,
    MemberOut,
    MemberUpdate,
    Msg,
    WorkspaceIn,
    WorkspaceOut,
    WorkspaceUpdate,
)
from app.services import access
from app.services.audit import audit
from app.services.documents import delete_kb_contents
from app.services.storage import get_storage

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def _out(ws: Workspace, role: str | None) -> WorkspaceOut:
    return WorkspaceOut.model_validate(ws).model_copy(update={"role": role})


@router.get("", response_model=list[WorkspaceOut])
def list_workspaces(cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == cu.id)
        .order_by(Workspace.is_personal.desc(), Workspace.created_at)
    ).all()
    return [_out(ws, role) for ws, role in rows]


@router.post("", response_model=WorkspaceOut, status_code=201)
def create_workspace(
    body: WorkspaceIn,
    request: Request,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    count = (
        db.scalar(
            select(func.count())
            .select_from(WorkspaceMember)
            .where(WorkspaceMember.user_id == cu.id, WorkspaceMember.role == Role.OWNER)
        )
        or 0
    )
    if count >= 20:
        raise AppError("Workspace limit reached (20 owned workspaces).", code="limit_reached")
    ws = Workspace(name=body.name.strip(), description=body.description, created_by=cu.id)
    db.add(ws)
    db.flush()
    db.add(WorkspaceMember(workspace_id=ws.id, user_id=cu.id, role=Role.OWNER))
    audit(
        db,
        "workspace.create",
        user_id=cu.id,
        workspace_id=ws.id,
        resource_type="workspace",
        resource_id=ws.id,
        ip=client_ip(request),
    )
    db.commit()
    return _out(ws, Role.OWNER)


@router.get("/{workspace_id}", response_model=WorkspaceOut)
def get_workspace(
    workspace_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    role = access.require_role(db, cu, workspace_id, access.READ)
    return _out(db.get(Workspace, workspace_id), role)


@router.patch("/{workspace_id}", response_model=WorkspaceOut)
def update_workspace(
    workspace_id: uuid.UUID,
    body: WorkspaceUpdate,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    role = access.require_role(db, cu, workspace_id, access.MANAGE)
    ws = db.get(Workspace, workspace_id)
    if body.name is not None:
        ws.name = body.name.strip()
    if body.description is not None:
        ws.description = body.description
    if body.retention_days is not None:
        ws.retention_days = body.retention_days
    if body.settings is not None:
        ai = body.settings.get("ai")
        settings = dict(ws.settings or {})
        if ai is not None:
            settings["ai"] = GenerationConfig(**ai).model_dump()  # validated, no secrets accepted
        ws.settings = settings
    audit(
        db,
        "workspace.update",
        user_id=cu.id,
        workspace_id=ws.id,
        resource_type="workspace",
        resource_id=ws.id,
    )
    db.commit()
    return _out(ws, role)


@router.delete("/{workspace_id}", response_model=Msg)
def delete_workspace(
    workspace_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    access.require_role(db, cu, workspace_id, access.OWN)
    ws = db.get(Workspace, workspace_id)
    if ws.is_personal:
        raise AppError("Your personal workspace cannot be deleted.", code="personal_workspace")
    prefixes = []
    for kb in db.scalars(select(KnowledgeBase).where(KnowledgeBase.workspace_id == workspace_id)):
        prefixes += delete_kb_contents(db, kb)
    audit(
        db,
        "workspace.delete",
        user_id=cu.id,
        resource_type="workspace",
        resource_id=workspace_id,
        details={"name": ws.name},
    )
    db.delete(ws)
    db.commit()
    get_storage().delete_prefix(f"ws/{workspace_id}/")
    return Msg(message="Workspace deleted")


# ---------------- members
@router.get("/{workspace_id}/members", response_model=list[MemberOut])
def list_members(
    workspace_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    access.require_role(db, cu, workspace_id, access.READ)
    rows = db.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.created_at)
    ).all()
    return [
        MemberOut(user_id=u.id, email=u.email, full_name=u.full_name, role=m.role, created_at=m.created_at)
        for m, u in rows
    ]


@router.post("/{workspace_id}/members", response_model=MemberOut, status_code=201)
def add_member(
    workspace_id: uuid.UUID,
    body: MemberIn,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.require_role(db, cu, workspace_id, access.MANAGE)
    ws = db.get(Workspace, workspace_id)
    if ws.is_personal:
        raise AppError(
            "Personal workspaces cannot be shared. Create a team workspace instead.",
            code="personal_workspace",
        )
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if user is None:
        # Invitations to unregistered emails would need an invite flow; we fail explicitly instead.
        raise NotFound("No DocuMind account exists for that email. Ask them to register first.")
    if access.membership(db, user.id, workspace_id):
        raise Conflict("That user is already a member.")
    m = WorkspaceMember(workspace_id=workspace_id, user_id=user.id, role=body.role)
    db.add(m)
    audit(
        db,
        "workspace.member_add",
        user_id=cu.id,
        workspace_id=workspace_id,
        resource_type="user",
        resource_id=user.id,
        details={"role": body.role},
    )
    db.commit()
    return MemberOut(
        user_id=user.id, email=user.email, full_name=user.full_name, role=m.role, created_at=m.created_at
    )


@router.patch("/{workspace_id}/members/{user_id}", response_model=Msg)
def update_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    body: MemberUpdate,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    my_role = access.require_role(db, cu, workspace_id, access.MANAGE)
    m = access.membership(db, user_id, workspace_id)
    if m is None:
        raise NotFound("Member not found")
    if m.role == Role.OWNER:
        raise Forbidden("The owner's role cannot be changed.")
    if body.role == "admin" and my_role != Role.OWNER:
        raise Forbidden("Only the owner can grant admin.")
    m.role = body.role
    audit(
        db,
        "workspace.member_role",
        user_id=cu.id,
        workspace_id=workspace_id,
        resource_type="user",
        resource_id=user_id,
        details={"role": body.role},
    )
    db.commit()
    return Msg(message="Role updated")


@router.delete("/{workspace_id}/members/{user_id}", response_model=Msg)
def remove_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user_id != cu.id:
        access.require_role(db, cu, workspace_id, access.MANAGE)
    m = access.membership(db, user_id, workspace_id)
    if m is None:
        raise NotFound("Member not found")
    if m.role == Role.OWNER:
        raise Forbidden("The owner cannot be removed.")
    db.delete(m)
    audit(
        db,
        "workspace.member_remove",
        user_id=cu.id,
        workspace_id=workspace_id,
        resource_type="user",
        resource_id=user_id,
    )
    db.commit()
    return Msg(message="Member removed")


@router.get("/{workspace_id}/audit-logs")
def audit_logs(
    workspace_id: uuid.UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    cu: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    access.require_role(db, cu, workspace_id, access.MANAGE)
    base = select(AuditLog).where(AuditLog.workspace_id == workspace_id)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.scalars(
        base.order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [
            {
                "id": str(r.id),
                "action": r.action,
                "user_id": str(r.user_id) if r.user_id else None,
                "resource_type": r.resource_type,
                "resource_id": r.resource_id,
                "ip_address": r.ip_address,
                "details": r.details,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }


@router.get("/{workspace_id}/export")
def export_workspace(
    workspace_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    """User data export (metadata + the caller's conversations). Original files are downloadable per document."""
    access.require_role(db, cu, workspace_id, access.MANAGE)
    ws = db.get(Workspace, workspace_id)
    kbs = db.scalars(select(KnowledgeBase).where(KnowledgeBase.workspace_id == workspace_id)).all()
    docs = db.scalars(select(Document).where(Document.workspace_id == workspace_id)).all()
    convs = db.scalars(
        select(Conversation).where(Conversation.workspace_id == workspace_id, Conversation.user_id == cu.id)
    ).all()
    audit(db, "workspace.export", user_id=cu.id, workspace_id=workspace_id)
    db.commit()
    return {
        "workspace": {
            "id": str(ws.id),
            "name": ws.name,
            "description": ws.description,
            "created_at": ws.created_at.isoformat(),
        },
        "knowledge_bases": [
            {
                "id": str(k.id),
                "name": k.name,
                "description": k.description,
                "instructions": k.instructions,
                "chunking_config": k.chunking_config,
                "retrieval_config": k.retrieval_config,
            }
            for k in kbs
        ],
        "documents": [
            {
                "id": str(d.id),
                "knowledge_base_id": str(d.knowledge_base_id),
                "title": d.title,
                "file_name": d.file_name,
                "size_bytes": d.size_bytes,
                "sha256": d.sha256,
                "status": d.status,
                "created_at": d.created_at.isoformat(),
            }
            for d in docs
        ],
        "conversations": [
            {
                "id": str(c.id),
                "title": c.title,
                "messages": [
                    {"role": m.role, "content": m.content, "created_at": m.created_at.isoformat()}
                    for m in db.scalars(
                        select(Message).where(Message.conversation_id == c.id).order_by(Message.created_at)
                    )
                ],
            }
            for c in convs
        ],
    }
