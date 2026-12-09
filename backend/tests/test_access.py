"""Who may do what: every route is checked against the permission matrix for every role, and everything a role can
read in the sample data is checked against the people it may see."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.permissions import Role
from app.main import app
from app.models import Employee, User
from app.services.access_scope import visible_employee_ids
from scripts.seed import DEMO_PASSWORD
from tests.conftest import login, make_employee, make_user
from tests.routes import V1, api_routes

ROUTES = api_routes()

# Routes that need no sign-in, and routes open to every signed-in user. A new route must either check a permission
# or be added here on purpose.
PUBLIC = {"POST /auth/login", "POST /auth/refresh", "GET /auth/session", "POST /auth/logout", "POST /auth/password-reset/request",
          "POST /auth/password-reset/confirm", "GET /auth/password-policy", "GET /health", "GET /health/ready",
          "GET /employees/{employee_id}/photo"}  # a photo through a signed, short-lived link (see test_photos)
SIGNED_IN = {"POST /auth/change-password", "GET /auth/me", "PATCH /auth/me/preferences",  # your own account
             "GET /lookups", "GET /documents/categories", "GET /settings/employee-code", "GET /ai/status",  # lists of choices
             "GET /notifications", "GET /notifications/unread-count", "POST /notifications/mark-read",  # your own
             "POST /client-errors",  # only writes to the server log
             # your own photo, or anyone's with employees:update (see test_photos)
             "POST /employees/{employee_id}/photo", "DELETE /employees/{employee_id}/photo",
             # strategic items check their own list of kinds per role and record (see test_relations)
             "GET /strategic/kinds", "GET /strategic/items", "POST /strategic/items", "PATCH /strategic/items/{item_id}",
             "POST /strategic/items/{item_id}/notes"}


def test_every_route_is_guarded():
    assert len(ROUTES) > 330
    assert {r.name for r in ROUTES if not r.signed_in} == PUBLIC
    assert {r.name for r in ROUTES if r.signed_in and not r.permissions and r.roles is None} == SIGNED_IN


def test_nothing_works_without_signing_in(client):
    for r in ROUTES:
        if r.name in PUBLIC:
            continue
        for headers in ({}, {"Authorization": "Bearer not-a-token"}):
            res = client.request(r.method, r.url(), json={}, headers=headers)
            assert res.status_code == 401, f"{r.name}: {res.status_code}"


@pytest.mark.parametrize("role", list(Role))
def test_every_route_follows_the_permission_matrix(client, db, role):
    me = make_employee(db)
    headers = login(client, make_user(db, role, employee=me).email)
    denied = 0
    for r in ROUTES:
        if r.name in PUBLIC or r.name == "POST /auth/change-password":
            continue
        res = client.request(r.method, r.url(999_999), json={}, headers=headers)
        assert res.status_code < 500, f"{role} {r.name}: {res.status_code} {res.text}"
        if not r.allows(role):
            denied += 1
            assert res.status_code == 403, f"{role} may not {r.name}, got {res.status_code}"
            assert res.json()["code"] == "forbidden", f"{r.name}: {res.text}"
        elif role == Role.ADMIN:
            assert res.status_code != 403, f"admin was refused {r.name}: {res.text}"
    assert {Role.ADMIN: 0, Role.HR: 1, Role.MANAGER: 60, Role.EMPLOYEE: 120}[role] <= denied


# ---- Record-level scope ----------------------------------------------------------------------
# Lists that show colleagues on purpose (a name and a job, nothing private), or that are shared with everyone involved.
SHARED = {
    "/relations/colleagues": "directory used to give feedback and kudos",
    "/relations/feedback": "public kudos",
    "/relations/events": "who takes part in an event",
}


def _people(value, path=""):
    """(employee id, where) for every reference to an employee in a JSON answer."""
    if isinstance(value, dict):
        if isinstance(value.get("employee_id"), int):
            yield value["employee_id"], f"{path}.employee_id"
        employee = value.get("employee")
        if isinstance(employee, dict) and isinstance(employee.get("id"), int):
            yield employee["id"], f"{path}.employee"
        for k, v in value.items():
            yield from _people(v, f"{path}.{k}")
    elif isinstance(value, list):
        for v in value:
            yield from _people(v, f"{path}[]")


def _crawl(client, headers):
    """Every GET route that answers with JSON, for the first few records of each kind."""
    for r in ROUTES:
        if r.method != "GET" or r.name in PUBLIC:
            continue
        params = len(re.findall(r"\{", r.path))
        for n in range(1, 13) if params else (1,):
            res = client.get(r.url(n), headers=headers)
            assert res.status_code < 500, f"{r.name} ({n}): {res.status_code} {res.text[:200]}"
            if res.status_code == 200 and res.headers["content-type"].startswith("application/json"):
                yield r, r.url(n), res.json()


@pytest.mark.parametrize("role", [Role.MANAGER, Role.EMPLOYEE])
def test_people_outside_the_scope_never_appear(client, sample, role):
    users = sample.scalars(select(User).where(User.role == role, User.employee_id.is_not(None))).all()
    user = min(users, key=lambda u: len(visible_employee_ids(sample, u)))
    mine = visible_employee_ids(sample, user)
    everyone = set(sample.scalars(select(Employee.id)))
    assert user.employee_id in mine and len(everyone - mine) > 10
    headers = login(client, user.email, DEMO_PASSWORD)
    leaks, read = {}, 0
    for r, url, body in _crawl(client, headers):
        read += 1
        path = r.path.removeprefix(V1)
        if any(path.startswith(p) for p in SHARED):
            continue
        outside = {f"{where} = {i}" for i, where in _people(body) if i not in mine}
        if outside:
            leaks[url] = sorted(outside)[:3]
    assert read > 40
    assert not leaks, "\n".join(f"{u}: {w}" for u, w in leaks.items())


@pytest.mark.parametrize("role", list(Role))
def test_every_list_and_record_opens(sample, role):
    """Each GET on the sample data, as each role: data or a normal refusal, never a crash."""
    with TestClient(app, raise_server_exceptions=False) as client:
        headers = login(client, f"{role.value}@example.com", DEMO_PASSWORD)
        for r in ROUTES:
            if r.method == "GET":
                for value in (1, 2):
                    res = client.get(r.url(value), headers=headers)
                    assert res.status_code < 500 or res.json().get("code") in ("ai_disabled", "device_error"), f"{r.name}: {res.status_code} {res.text[:200]}"
                    if r.url(1) == r.url(2):
                        break
