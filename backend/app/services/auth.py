from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, Conflict, Unauthorized
from app.core.security import (
    create_access_token,
    hash_password,
    needs_rehash,
    new_opaque_token,
    sha256_hex,
    validate_password_strength,
    verify_password,
)
from app.models import AuthToken, Role, TokenPurpose, User, UserSession, Workspace, WorkspaceMember
from app.models.base import utcnow
from app.services.audit import audit
from app.services.email import send_email


def _check_password(password: str) -> None:
    problems = validate_password_strength(password)
    if problems:
        raise AppError(" ".join(problems), code="weak_password", status=422)


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == email.lower()))


def register(db: Session, email: str, password: str, full_name: str, ip: str | None) -> User:
    _check_password(password)
    if get_user_by_email(db, email):
        raise Conflict("An account with this email already exists", code="email_taken")
    user = User(email=email.strip(), password_hash=hash_password(password), full_name=full_name.strip())
    db.add(user)
    db.flush()
    ws = Workspace(
        name=f"{(full_name.strip() or email.split('@')[0])[:80]}'s workspace",
        is_personal=True,
        created_by=user.id,
    )
    db.add(ws)
    db.flush()
    db.add(WorkspaceMember(workspace_id=ws.id, user_id=user.id, role=Role.OWNER))
    audit(
        db,
        "auth.register",
        user_id=user.id,
        workspace_id=ws.id,
        resource_type="user",
        resource_id=user.id,
        ip=ip,
    )
    issue_email_verification(db, user)
    return user


def _issue_token(db: Session, user: User, purpose: TokenPurpose, ttl: timedelta) -> str:
    raw = new_opaque_token()
    db.add(AuthToken(user_id=user.id, purpose=purpose, token_hash=sha256_hex(raw), expires_at=utcnow() + ttl))
    return raw


def issue_email_verification(db: Session, user: User) -> None:
    raw = _issue_token(db, user, TokenPurpose.EMAIL_VERIFY, timedelta(days=2))
    url = f"{get_settings().public_app_url}/verify-email?token={raw}"
    send_email(user.email, "Verify your DocuMind AI email", f"Confirm your email address: {url}")


def _consume_token(db: Session, raw: str, purpose: TokenPurpose) -> User:
    tok = db.scalar(
        select(AuthToken).where(AuthToken.token_hash == sha256_hex(raw), AuthToken.purpose == purpose)
    )
    if tok is None or tok.used_at is not None or tok.expires_at < utcnow():
        raise AppError("This link is invalid or has expired", code="invalid_token")
    tok.used_at = utcnow()
    user = db.get(User, tok.user_id)
    if user is None:
        raise AppError("This link is invalid or has expired", code="invalid_token")
    return user


def verify_email(db: Session, raw: str) -> User:
    user = _consume_token(db, raw, TokenPurpose.EMAIL_VERIFY)
    user.email_verified_at = user.email_verified_at or utcnow()
    audit(db, "auth.email_verified", user_id=user.id, resource_type="user", resource_id=user.id)
    return user


def request_password_reset(db: Session, email: str, ip: str | None) -> None:
    user = get_user_by_email(db, email)
    if user is None or not user.is_active:
        return  # same response either way: no account enumeration
    raw = _issue_token(db, user, TokenPurpose.PASSWORD_RESET, timedelta(hours=1))
    url = f"{get_settings().public_app_url}/reset-password?token={raw}"
    send_email(user.email, "Reset your DocuMind AI password", f"Reset your password (valid 1 hour): {url}")
    audit(db, "auth.password_reset_requested", user_id=user.id, ip=ip)


def reset_password(db: Session, raw: str, new_password: str, ip: str | None) -> None:
    _check_password(new_password)
    user = _consume_token(db, raw, TokenPurpose.PASSWORD_RESET)
    user.password_hash = hash_password(new_password)
    revoke_all_sessions(db, user.id)
    audit(db, "auth.password_reset", user_id=user.id, ip=ip)


def change_password(db: Session, user: User, current: str, new: str, keep_session: uuid.UUID) -> None:
    if not verify_password(current, user.password_hash):
        raise AppError("Current password is incorrect", code="invalid_credentials", status=400)
    _check_password(new)
    user.password_hash = hash_password(new)
    revoke_all_sessions(db, user.id, except_id=keep_session)
    audit(db, "auth.password_changed", user_id=user.id)


def authenticate(db: Session, email: str, password: str) -> User:
    user = get_user_by_email(db, email)
    ok = verify_password(password, user.password_hash if user else None)
    if not ok or user is None or not user.is_active:
        raise Unauthorized("Invalid email or password", code="invalid_credentials")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.last_login_at = utcnow()
    return user


def create_session(db: Session, user: User, user_agent: str | None, ip: str | None) -> tuple[str, str, int]:
    """Returns (access_token, refresh_token, access_ttl_seconds)."""
    refresh = new_opaque_token()
    sess = UserSession(
        user_id=user.id,
        refresh_token_hash=sha256_hex(refresh),
        user_agent=(user_agent or "")[:400],
        ip_address=ip,
        expires_at=utcnow() + timedelta(days=get_settings().refresh_token_ttl_days),
    )
    db.add(sess)
    db.flush()
    access, ttl = create_access_token(user.id, sess.id)
    return access, refresh, ttl


def rotate_refresh(db: Session, refresh: str, user_agent: str | None, ip: str | None) -> tuple[str, str, int]:
    sess = db.scalar(select(UserSession).where(UserSession.refresh_token_hash == sha256_hex(refresh)))
    if sess is None:
        raise Unauthorized("Session expired. Please sign in again.", code="session_expired")
    if sess.revoked_at is not None:
        # A rotated-out token was replayed: treat as theft, revoke every session of this user.
        # A short grace window tolerates benign races (two tabs refreshing at the same moment).
        if sess.replaced_by_id is not None and utcnow() - sess.revoked_at > timedelta(seconds=30):
            revoke_all_sessions(db, sess.user_id)
            audit(db, "auth.refresh_reuse_detected", user_id=sess.user_id, ip=ip)
            db.commit()
        raise Unauthorized("Session expired. Please sign in again.", code="session_expired")
    if sess.expires_at < utcnow():
        raise Unauthorized("Session expired. Please sign in again.", code="session_expired")
    user = db.get(User, sess.user_id)
    if user is None or not user.is_active:
        raise Unauthorized("Account is disabled")
    access, new_refresh, ttl = create_session(db, user, user_agent, ip)
    new_sess = db.scalar(select(UserSession).where(UserSession.refresh_token_hash == sha256_hex(new_refresh)))
    sess.revoked_at = utcnow()
    sess.replaced_by_id = new_sess.id if new_sess else None
    return access, new_refresh, ttl


def revoke_session_by_refresh(db: Session, refresh: str) -> None:
    sess = db.scalar(select(UserSession).where(UserSession.refresh_token_hash == sha256_hex(refresh)))
    if sess and sess.revoked_at is None:
        sess.revoked_at = utcnow()


def revoke_all_sessions(db: Session, user_id: uuid.UUID, except_id: uuid.UUID | None = None) -> None:
    stmt = update(UserSession).where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
    if except_id:
        stmt = stmt.where(UserSession.id != except_id)
    db.execute(stmt.values(revoked_at=utcnow()))
