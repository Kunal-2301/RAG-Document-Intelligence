from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.deps import CurrentUser, client_ip, get_current_user
from app.core.errors import Forbidden, NotFound, Unauthorized
from app.core.redis import rate_limit
from app.models import UserSession
from app.models.base import utcnow
from app.schemas.core import (
    ForgotPasswordIn,
    LoginIn,
    Msg,
    PasswordChangeIn,
    ProfileUpdate,
    RegisterIn,
    ResetPasswordIn,
    SessionOut,
    TokenOut,
    UserOut,
    VerifyEmailIn,
)
from app.services import auth as svc
from app.services.audit import audit

router = APIRouter(prefix="/auth", tags=["auth"])
REFRESH_COOKIE = "dm_refresh"
CSRF_HEADER = "x-requested-with"


def _set_refresh_cookie(resp: Response, token: str) -> None:
    s = get_settings()
    resp.set_cookie(
        REFRESH_COOKIE,
        token,
        max_age=s.refresh_token_ttl_days * 86400,
        httponly=True,
        secure=s.cookie_secure,
        samesite="strict",
        path="/api/v1/auth",
    )


def _require_csrf_header(request: Request) -> None:
    # Cookie-authenticated endpoints require a custom header: browsers cannot attach it cross-site
    # without a CORS preflight, which our CORS policy rejects for foreign origins.
    if request.headers.get(CSRF_HEADER) != "documind":
        raise Forbidden("Missing CSRF header", code="csrf")


def user_out(u) -> UserOut:
    return UserOut(
        id=u.id,
        email=u.email,
        full_name=u.full_name,
        email_verified=u.email_verified_at is not None,
        preferences=u.preferences or {},
        created_at=u.created_at,
    )


@router.post("/register", response_model=TokenOut, status_code=201)
def register(
    body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)
) -> TokenOut:
    ip = client_ip(request)
    rate_limit(f"register:{ip}", get_settings().rate_limit_auth_per_minute)
    user = svc.register(db, body.email, body.password, body.full_name, ip)
    access, refresh, ttl = svc.create_session(db, user, request.headers.get("user-agent"), ip)
    db.commit()
    _set_refresh_cookie(response, refresh)
    return TokenOut(access_token=access, expires_in=ttl)


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> TokenOut:
    ip = client_ip(request)
    limit = get_settings().rate_limit_auth_per_minute
    rate_limit(f"login:ip:{ip}", limit * 3)
    rate_limit(f"login:email:{body.email.lower()}", limit)
    try:
        user = svc.authenticate(db, body.email, body.password)
    except Unauthorized:
        audit(db, "auth.login_failed", ip=ip, details={"email": body.email.lower()})
        db.commit()
        raise
    access, refresh, ttl = svc.create_session(db, user, request.headers.get("user-agent"), ip)
    audit(db, "auth.login", user_id=user.id, ip=ip)
    db.commit()
    _set_refresh_cookie(response, refresh)
    return TokenOut(access_token=access, expires_in=ttl)


@router.post("/refresh", response_model=TokenOut)
def refresh(request: Request, response: Response, db: Session = Depends(get_db)) -> TokenOut:
    _require_csrf_header(request)
    token = request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise Unauthorized("Not signed in", code="session_expired")
    access, new_refresh, ttl = svc.rotate_refresh(
        db, token, request.headers.get("user-agent"), client_ip(request)
    )
    db.commit()
    _set_refresh_cookie(response, new_refresh)
    return TokenOut(access_token=access, expires_in=ttl)


@router.post("/logout", response_model=Msg)
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> Msg:
    _require_csrf_header(request)
    token = request.cookies.get(REFRESH_COOKIE)
    if token:
        svc.revoke_session_by_refresh(db, token)
        db.commit()
    response.delete_cookie(REFRESH_COOKIE, path="/api/v1/auth")
    return Msg(message="Signed out")


@router.post("/forgot-password", response_model=Msg)
def forgot_password(body: ForgotPasswordIn, request: Request, db: Session = Depends(get_db)) -> Msg:
    ip = client_ip(request)
    rate_limit(f"forgot:{ip}", get_settings().rate_limit_auth_per_minute)
    svc.request_password_reset(db, body.email, ip)
    db.commit()
    return Msg(message="If an account exists for that email, a reset link has been sent.")


@router.post("/reset-password", response_model=Msg)
def reset_password(body: ResetPasswordIn, request: Request, db: Session = Depends(get_db)) -> Msg:
    ip = client_ip(request)
    rate_limit(f"reset:{ip}", get_settings().rate_limit_auth_per_minute)
    svc.reset_password(db, body.token, body.new_password, ip)
    db.commit()
    return Msg(message="Password updated. Please sign in.")


@router.post("/verify-email", response_model=Msg)
def verify_email(body: VerifyEmailIn, db: Session = Depends(get_db)) -> Msg:
    svc.verify_email(db, body.token)
    db.commit()
    return Msg(message="Email verified")


@router.post("/resend-verification", response_model=Msg)
def resend_verification(cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> Msg:
    rate_limit(f"verify:{cu.id}", 3)
    if cu.user.email_verified_at is None:
        svc.issue_email_verification(db, cu.user)
        db.commit()
    return Msg(message="Verification email sent")


@router.get("/me", response_model=UserOut)
def me(cu: CurrentUser = Depends(get_current_user)) -> UserOut:
    return user_out(cu.user)


@router.patch("/me", response_model=UserOut)
def update_me(
    body: ProfileUpdate, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    if body.full_name is not None:
        cu.user.full_name = body.full_name.strip()
    if body.preferences is not None:
        allowed = {"theme", "answer_style", "default_workspace_id", "default_knowledge_base_id", "density"}
        cu.user.preferences = {
            **(cu.user.preferences or {}),
            **{k: v for k, v in body.preferences.items() if k in allowed},
        }
    db.commit()
    return user_out(cu.user)


@router.post("/change-password", response_model=Msg)
def change_password(
    body: PasswordChangeIn, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    rate_limit(f"chpw:{cu.id}", 5)
    svc.change_password(db, cu.user, body.current_password, body.new_password, cu.session_id)
    db.commit()
    return Msg(message="Password changed. Other sessions were signed out.")


@router.get("/sessions", response_model=list[SessionOut])
def sessions(cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[SessionOut]:
    rows = db.scalars(
        select(UserSession)
        .where(
            UserSession.user_id == cu.id, UserSession.revoked_at.is_(None), UserSession.expires_at > utcnow()
        )
        .order_by(UserSession.created_at.desc())
    ).all()
    return [SessionOut.model_validate(r).model_copy(update={"current": r.id == cu.session_id}) for r in rows]


@router.delete("/sessions/{session_id}", response_model=Msg)
def revoke_session(
    session_id: uuid.UUID, cu: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)
):
    sess = db.get(UserSession, session_id)
    if sess is None or sess.user_id != cu.id:
        raise NotFound("Session not found")
    sess.revoked_at = utcnow()
    audit(db, "auth.session_revoked", user_id=cu.id, resource_type="session", resource_id=session_id)
    db.commit()
    return Msg(message="Session revoked")
