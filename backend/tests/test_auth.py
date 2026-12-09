"""Login, logout, refresh rotation, lockout and password reset."""
from __future__ import annotations

from app.core.config import settings
from app.core.permissions import Role
from app.services import auth as auth_service
from tests.conftest import PASSWORD, login, make_user

LOGIN = "/api/v1/auth/login"


def test_login_success_returns_token_user_and_cookies(client, db):
    user = make_user(db, Role.HR, email="hr.person@example.com")
    res = client.post(LOGIN, json={"email": "HR.Person@Example.com", "password": PASSWORD})  # case-insensitive
    assert res.status_code == 200
    body = res.json()
    assert body["access_token"] and body["token_type"] == "bearer"
    assert body["user"]["email"] == user.email
    assert body["user"]["role"] == "hr"
    assert "employees" in body["user"]["permissions"]
    assert "hrms_refresh" in res.cookies and "hrms_csrf" in res.cookies
    assert res.headers.get("x-request-id")


def test_login_wrong_password_is_generic(client, db):
    make_user(db, Role.EMPLOYEE, email="e@example.com")
    res = client.post(LOGIN, json={"email": "e@example.com", "password": "wrong"})
    assert res.status_code == 401
    assert res.json()["detail"] == auth_service.INVALID_CREDENTIALS
    # Unknown email gets the same message (no account enumeration)
    res2 = client.post(LOGIN, json={"email": "nobody@example.com", "password": "wrong"})
    assert res2.status_code == 401 and res2.json()["detail"] == res.json()["detail"]


def test_account_locks_after_max_failed_attempts(client, db):
    make_user(db, Role.EMPLOYEE, email="lock@example.com")
    for _ in range(settings.max_failed_login_attempts - 1):
        assert client.post(LOGIN, json={"email": "lock@example.com", "password": "bad"}).status_code == 401
    res = client.post(LOGIN, json={"email": "lock@example.com", "password": "bad"})
    assert res.status_code == 423
    # Even the correct password is refused while locked
    res = client.post(LOGIN, json={"email": "lock@example.com", "password": PASSWORD})
    assert res.status_code == 423
    assert res.json()["code"] == "account_locked"


def test_admin_can_unlock(client, db, auth_as):
    target = make_user(db, Role.EMPLOYEE, email="locked2@example.com")
    for _ in range(settings.max_failed_login_attempts):
        client.post(LOGIN, json={"email": target.email, "password": "bad"})
    _, admin_headers = auth_as(Role.ADMIN)
    assert client.post(f"/api/v1/users/{target.id}/unlock", headers=admin_headers).status_code == 200
    assert client.post(LOGIN, json={"email": target.email, "password": PASSWORD}).status_code == 200


def test_disabled_account_cannot_login(client, db):
    user = make_user(db, Role.EMPLOYEE, email="off@example.com")
    user.is_active = False
    db.commit()
    assert client.post(LOGIN, json={"email": "off@example.com", "password": PASSWORD}).status_code == 401


def test_protected_route_requires_token(client):
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_refresh_rotates_and_detects_reuse(client, db):
    make_user(db, Role.EMPLOYEE, email="r@example.com")
    client.post(LOGIN, json={"email": "r@example.com", "password": PASSWORD})
    old_refresh = client.cookies.get("hrms_refresh")
    csrf = client.cookies.get("hrms_csrf")

    # Missing CSRF header is rejected
    assert client.post("/api/v1/auth/refresh").status_code == 403

    res = client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": csrf})
    assert res.status_code == 200
    new_csrf = res.json()["csrf_token"]
    assert client.cookies.get("hrms_refresh") != old_refresh

    # Replaying the old (revoked) refresh token fails...
    newest_refresh = client.cookies.get("hrms_refresh")
    client.cookies.clear()
    replay = {"Cookie": f"hrms_refresh={old_refresh}; hrms_csrf={new_csrf}", "X-CSRF-Token": new_csrf}
    assert client.post("/api/v1/auth/refresh", headers=replay).status_code == 401
    # ...and revokes every session, including the newest token (theft response)
    newest = {"Cookie": f"hrms_refresh={newest_refresh}; hrms_csrf={new_csrf}", "X-CSRF-Token": new_csrf}
    assert client.post("/api/v1/auth/refresh", headers=newest).status_code == 401


def test_session_check_and_sign_out_at_start(client, db):
    from app.services import auth as auth_service

    make_user(db, Role.EMPLOYEE, email="s@example.com")
    assert client.get("/api/v1/auth/session").json() == {"active": False}  # never signed in: no error either
    client.post(LOGIN, json={"email": "s@example.com", "password": PASSWORD})
    token, csrf = client.cookies.get("hrms_refresh"), client.cookies.get("hrms_csrf")
    assert client.get("/api/v1/auth/session").json() == {"active": True}
    assert client.get("/api/v1/auth/session").json() == {"active": True}  # asking does not use the session up

    assert auth_service.end_all_sessions(db) >= 1  # what `python run.py` does at every start
    res = client.get("/api/v1/auth/session")
    assert res.status_code == 200 and res.json() == {"active": False}
    assert "hrms_refresh" not in client.cookies and "hrms_csrf" not in client.cookies  # the ended session's cookies are removed
    old = {"Cookie": f"hrms_refresh={token}; hrms_csrf={csrf}", "X-CSRF-Token": csrf}
    assert client.post("/api/v1/auth/refresh", headers=old).status_code == 401


def test_session_check_treats_an_old_token_as_stolen(client, db):
    make_user(db, Role.EMPLOYEE, email="t@example.com")
    client.post(LOGIN, json={"email": "t@example.com", "password": PASSWORD})
    old, csrf = client.cookies.get("hrms_refresh"), client.cookies.get("hrms_csrf")
    new_csrf = client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": csrf}).json()["csrf_token"]
    newest = client.cookies.get("hrms_refresh")
    client.cookies.clear()
    assert client.get("/api/v1/auth/session", headers={"Cookie": f"hrms_refresh={old}"}).json() == {"active": False}
    assert client.get("/api/v1/auth/session", headers={"Cookie": f"hrms_refresh={newest}"}).json() == {"active": False}
    again = {"Cookie": f"hrms_refresh={newest}; hrms_csrf={new_csrf}", "X-CSRF-Token": new_csrf}
    assert client.post("/api/v1/auth/refresh", headers=again).status_code == 401
    assert client.get("/api/v1/auth/session", headers={"Cookie": "hrms_refresh=garbage"}).json() == {"active": False}


def test_logout_revokes_refresh_token(client, db):
    make_user(db, Role.EMPLOYEE, email="out@example.com")
    client.post(LOGIN, json={"email": "out@example.com", "password": PASSWORD})
    refresh_token = client.cookies.get("hrms_refresh")
    csrf = client.cookies.get("hrms_csrf")
    assert client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
    client.cookies.clear()
    replay = {"Cookie": f"hrms_refresh={refresh_token}; hrms_csrf={csrf}", "X-CSRF-Token": csrf}
    assert client.post("/api/v1/auth/refresh", headers=replay).status_code == 401


def test_password_reset_flow(client, db):
    make_user(db, Role.EMPLOYEE, email="reset@example.com")
    # Generic response for unknown and known emails
    r1 = client.post("/api/v1/auth/password-reset/request", json={"email": "unknown@example.com"})
    r2 = client.post("/api/v1/auth/password-reset/request", json={"email": "reset@example.com"})
    assert r1.status_code == r2.status_code == 202 and r1.json() == r2.json()

    token = auth_service.request_password_reset(db, "reset@example.com")
    weak = client.post("/api/v1/auth/password-reset/confirm", json={"token": token, "new_password": "weak"})
    assert weak.status_code == 422

    new_pw = "N3w!Secure#Pass"
    ok = client.post("/api/v1/auth/password-reset/confirm", json={"token": token, "new_password": new_pw})
    assert ok.status_code == 200
    # Token is single-use
    again = client.post("/api/v1/auth/password-reset/confirm", json={"token": token, "new_password": new_pw + "x"})
    assert again.status_code == 400
    assert login(client, "reset@example.com", new_pw)


def test_theme_preference_saved_per_user(client, db):
    user = make_user(db, Role.EMPLOYEE, email="theme@example.com")
    headers = login(client, user.email)
    res = client.patch("/api/v1/auth/me/preferences", json={"theme_preference": "dark"}, headers=headers)
    assert res.status_code == 200 and res.json()["theme_preference"] == "dark"
    assert client.get("/api/v1/auth/me", headers=headers).json()["theme_preference"] == "dark"


def test_login_is_audited(client, db):
    from sqlalchemy import select

    from app.models import AuditLog

    user = make_user(db, Role.EMPLOYEE, email="aud@example.com")
    login(client, user.email)
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.user_id == user.id)))
    assert "login" in actions
