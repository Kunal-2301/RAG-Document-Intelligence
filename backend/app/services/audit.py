from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import request_id_var
from app.models import AuditLog

log = logging.getLogger("documind.audit")


def audit(
    db: Session,
    action: str,
    *,
    user_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    resource_type: str | None = None,
    resource_id: Any = None,
    ip: str | None = None,
    details: dict | None = None,
) -> None:
    """Append an audit record to the current transaction (committed with the action itself)."""
    db.add(
        AuditLog(
            action=action,
            user_id=user_id,
            workspace_id=workspace_id,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id is not None else None,
            ip_address=ip,
            request_id=request_id_var.get(),
            details=details or {},
        )
    )
    log.info(
        "audit", extra={"action": action, "resource_type": resource_type, "resource_id": str(resource_id)}
    )
