from __future__ import annotations

import re

from tests.conftest import PASSWORD, Api

CSRF = {"X-Requested-With": "documind"}


def test_register_login_me(client):
    api = Api(client, "alice@example.com")
    me = api.get("/api/v1/auth/me")
    assert me.status_code == 200 and me.json()["email"] == "alice@example.com"
    assert me.json()["email_verified"] is False
    ws = api.get("/api/v1/workspaces").json()
    assert len(ws) == 1 and ws[0]["is_personal"] and ws[0]["role"] == "owner"

    r = client.post("/api/v1/auth/login", json={"email": "ALICE@example.com", "password": PASSWORD})
    assert r.status_code == 200 and r.json()["access_token"]
    assert "dm_refresh" in r.cookies


def test_register_validation(client):
    weak = client.post("/api/v1/auth/register", json={"email": "bob@example.com", "password": "short"})
    assert weak.status_code == 422 and weak.json()["error"]["code"] == "weak_password"
    bad_email = client.post("/api/v1/auth/register", json={"email": "not-an-email", "password": PASSWORD})
    assert bad_email.status_code == 422
    Api(client, "dup@example.com")
    dup = client.post("/api/v1/auth/register", json={"email": "DUP@example.com", "password": PASSWORD})
    assert dup.status_code == 409


def test_login_failures_do_not_enumerate(client):
    Api(client, "carol@example.com")
    wrong_pw = client.post(
        "/api/v1/auth/login", json={"email": "carol@example.com", "password": "Wrong-Passw0rd!"}
    )
    no_user = client.post(
        "/api/v1/auth/login", json={"email": "nobody@example.com", "password": "Wrong-Passw0rd!"}
    )
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json()["error"]["message"] == no_user.json()["error"]["message"]


def test_protected_routes_require_auth(client):
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/workspaces").status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_refresh_rotation_and_reuse_detection(client):
    Api(client, "dave@example.com")
    client.cookies.clear()
    login = client.post("/api/v1/auth/login", json={"email": "dave@example.com", "password": PASSWORD})
    old_refresh = login.cookies["dm_refresh"]
    # CSRF header required
    client.cookies.set("dm_refresh", old_refresh, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh").status_code == 403
    r = client.post("/api/v1/auth/refresh", headers=CSRF)
    assert r.status_code == 200
    new_refresh = r.cookies["dm_refresh"]
    assert new_refresh != old_refresh
    # Replaying the rotated-out token inside the grace window is rejected without nuking sessions.
    client.cookies.clear()
    client.cookies.set("dm_refresh", old_refresh, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh", headers=CSRF).status_code == 401
    client.cookies.clear()
    client.cookies.set("dm_refresh", new_refresh, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh", headers=CSRF).status_code == 200


def test_refresh_reuse_after_grace_revokes_all(client):
    from datetime import timedelta

    from app.core.db import session_scope
    from app.models import UserSession

    Api(client, "erin@example.com")
    client.cookies.clear()
    login = client.post("/api/v1/auth/login", json={"email": "erin@example.com", "password": PASSWORD})
    access = login.json()["access_token"]
    stolen = login.cookies["dm_refresh"]
    client.cookies.set("dm_refresh", stolen, path="/api/v1/auth")
    rotated = client.post("/api/v1/auth/refresh", headers=CSRF)
    assert rotated.status_code == 200
    with session_scope() as db:  # age the rotation beyond the grace window
        for s in db.query(UserSession).filter(UserSession.revoked_at.isnot(None)):
            s.revoked_at = s.revoked_at - timedelta(minutes=5)
    client.cookies.clear()
    client.cookies.set("dm_refresh", stolen, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh", headers=CSRF).status_code == 401
    # every session (including the legit rotated one) is now revoked
    new_access = rotated.json()["access_token"]
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access}"}).status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"}).status_code == 401


def test_logout_revokes_session(client):
    api = Api(client, "frank@example.com")
    assert client.post("/api/v1/auth/logout", headers=CSRF).status_code == 200
    assert api.get("/api/v1/auth/me").status_code == 401


def test_password_reset_flow(client):
    from app.services.email import OUTBOX

    api = Api(client, "gina@example.com")
    OUTBOX.clear()
    r = client.post("/api/v1/auth/forgot-password", json={"email": "gina@example.com"})
    assert r.status_code == 200
    unknown = client.post("/api/v1/auth/forgot-password", json={"email": "ghost@example.com"})
    assert unknown.json() == r.json()  # no enumeration
    token = re.search(r"token=([\w\-]+)", OUTBOX[-1]["body"]).group(1)
    assert (
        client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": "weak"}).status_code
        == 422
    )
    ok = client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": "N3w-Secure-Pass!"})
    assert ok.status_code == 200
    reuse = client.post(
        "/api/v1/auth/reset-password", json={"token": token, "new_password": "An0ther-Pass!!"}
    )
    assert reuse.status_code == 400
    assert api.get("/api/v1/auth/me").status_code == 401  # sessions revoked
    assert (
        client.post(
            "/api/v1/auth/login", json={"email": "gina@example.com", "password": "N3w-Secure-Pass!"}
        ).status_code
        == 200
    )


def test_email_verification(client):
    from app.services.email import OUTBOX

    OUTBOX.clear()
    api = Api(client, "hank@example.com")
    token = re.search(r"token=([\w\-]+)", OUTBOX[-1]["body"]).group(1)
    assert client.post("/api/v1/auth/verify-email", json={"token": token}).status_code == 200
    assert api.get("/api/v1/auth/me").json()["email_verified"] is True


def test_change_password_and_sessions(client):
    api = Api(client, "ivy@example.com")
    sessions = api.get("/api/v1/auth/sessions").json()
    assert len(sessions) == 1 and sessions[0]["current"]
    bad = api.post(
        "/api/v1/auth/change-password", json={"current_password": "nope", "new_password": "N3w-Secure-Pass!"}
    )
    assert bad.status_code == 400
    ok = api.post(
        "/api/v1/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "N3w-Secure-Pass!"},
    )
    assert ok.status_code == 200
    assert api.get("/api/v1/auth/me").status_code == 200  # current session kept


def test_rate_limit_login(client, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "rate_limit_enabled", True)
    monkeypatch.setattr(get_settings(), "rate_limit_auth_per_minute", 3)
    codes = [
        client.post(
            "/api/v1/auth/login", json={"email": "rl@example.com", "password": "Wrong-Passw0rd!"}
        ).status_code
        for _ in range(5)
    ]
    assert 429 in codes


def test_profile_update(api):
    r = api.patch(
        "/api/v1/auth/me",
        json={"full_name": "New Name", "preferences": {"answer_style": "concise", "evil": 1}},
    )
    assert r.status_code == 200
    assert r.json()["full_name"] == "New Name"
    assert r.json()["preferences"] == {"answer_style": "concise"}
