from __future__ import annotations

import uuid
from dataclasses import dataclass

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import Unauthorized
from app.core.security import decode_access_token
from app.models import User, UserSession
from app.models.base import utcnow

_bearer = HTTPBearer(auto_error=False)


@dataclass
class CurrentUser:
    user: User
    session_id: uuid.UUID

    @property
    def id(self) -> uuid.UUID:
        return self.user.id


def _resolve(db: Session, token: str) -> CurrentUser:
    try:
        payload = decode_access_token(token)
        user_id = uuid.UUID(payload["sub"])
        session_id = uuid.UUID(payload["sid"])
    except (jwt.PyJWTError, ValueError, KeyError) as e:
        raise Unauthorized("Invalid or expired access token") from e
    sess = db.get(UserSession, session_id)
    if sess is None or sess.user_id != user_id or sess.revoked_at is not None or sess.expires_at < utcnow():
        raise Unauthorized("Session is no longer valid")
    user = db.scalar(select(User).where(User.id == user_id))
    if user is None or not user.is_active:
        raise Unauthorized("Account is disabled")
    return CurrentUser(user=user, session_id=session_id)


def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> CurrentUser:
    token = creds.credentials if creds else None
    # EventSource cannot set headers; SSE endpoints accept the short-lived access token as a query param.
    if token is None and request.url.path.endswith("/events"):
        token = request.query_params.get("access_token")
    if not token:
        raise Unauthorized("Authentication required")
    return _resolve(db, token)


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None
