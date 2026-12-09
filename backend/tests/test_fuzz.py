"""Hostile input on every route: whatever is sent, the answer is a normal error - never a crash (500), and never SQL that runs.

`FUZZ_ROUNDS=20 pytest tests/test_fuzz.py` tries more values per field."""
from __future__ import annotations

import os
import random

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.core.permissions import Role
from app.main import app
from app.models import Employee, User
from scripts.seed import DEMO_PASSWORD
from tests.conftest import login, make_user
from tests.routes import V1, api_routes

ROUNDS = int(os.environ.get("FUZZ_ROUNDS", "2"))
PATH_VALUES = [0, -1, 2**31, 2**63, 10**40, "abc", "1%27%20OR%201=1--", "%00", "..%2f..%2fetc%2fpasswd", "x" * 3000]
TEXTS = ["", " ", "' OR 1=1 --", '"; DROP TABLE users; --', "%' UNION SELECT hashed_password FROM users --", "<script>alert(1)</script>",
         "{{7*7}}${7*7}#{7*7}", "../../../../etc/passwd", "C:\\Windows\\win.ini", "=cmd|' /C calc'!A0", "a\x00b", "\ud83d\ude00" * 50,
         "\u202e\u200b", "x" * 20_000, "NaN", "1e309", "9999-99-99", "0000-00-00", "2026-02-30", "é" * 300, "\r\nSet-Cookie: a=b"]
OTHERS = [None, True, 0, -1, 2**31, 2**63, 2**70, -2**70, 1e308, 1.5, [], [None], {}, {"a": 1}, [[[[]]]], "1", ["x"] * 2000]
SKIP = {"POST /auth/logout", "POST /auth/password-reset/request"}


def _schema(api: dict, node: dict) -> dict:
    while "$ref" in node:
        node = api["components"]["schemas"][node["$ref"].rsplit("/", 1)[1]]
    return node


def _valid(api: dict, node: dict, depth: int = 0):
    """A plausible value for a JSON schema, so that one hostile field at a time gets past the rest of the form."""
    node = _schema(api, node)
    if "default" in node and node["default"] is not None:
        return node["default"]
    if "const" in node:
        return node["const"]
    if "enum" in node:
        return node["enum"][0]
    for key in ("anyOf", "oneOf", "allOf"):
        if key in node:
            return _valid(api, node[key][0], depth)
    kind, fmt = node.get("type"), node.get("format")
    if kind == "object":
        if depth > 4:
            return {}
        return {k: _valid(api, v, depth + 1) for k, v in node.get("properties", {}).items()}
    if kind == "array":
        return [_valid(api, node.get("items", {}), depth + 1)] if depth < 4 else []
    if kind == "integer":
        return int(max(1, node.get("minimum", 1)))
    if kind == "number":
        return max(1, node.get("minimum", 1))
    if kind == "boolean":
        return True
    if fmt == "date":
        return "2026-12-01"
    if fmt == "date-time":
        return "2026-12-01T10:00:00Z"
    if fmt == "time":
        return "09:30:00"
    if fmt == "email":
        return "someone@example.com"
    return ("Sample text for this field " * 10)[:max(node.get("minLength", 0), min(node.get("maxLength", 20), 20))]


def _mutations(api: dict, body, rng: random.Random):
    """(what, body) with one field at a time replaced, plus bodies of the wrong shape."""
    yield "nothing", {}
    yield "a list", []
    if not isinstance(body, dict):
        return
    yield "valid", body
    for name, value in body.items():
        pool = TEXTS + OTHERS if not isinstance(value, (dict, list)) else OTHERS + TEXTS[:6]
        for bad in rng.sample(pool, min(ROUNDS, len(pool))):
            yield f"{name}={bad!r:.60}", {**body, name: bad}
        if isinstance(value, dict):
            for inner in value:
                for bad in rng.sample(TEXTS + OTHERS, min(ROUNDS, 3)):
                    yield f"{name}.{inner}={bad!r:.60}", {**body, name: {**value, inner: bad}}
        elif isinstance(value, list) and value and isinstance(value[0], dict):
            for inner in value[0]:
                for bad in rng.sample(TEXTS + OTHERS, min(ROUNDS, 3)):
                    yield f"{name}[].{inner}={bad!r:.60}", {**body, name: [{**value[0], inner: bad}]}


def _send(client, problems, what, method, url, headers, **kw):
    headers = {**headers}
    try:
        res = client.request(method, url, headers=headers, **kw)
    except (ValueError, UnicodeError):  # the test client itself refuses to send it
        return None
    if res.status_code >= 500 and res.status_code != 503:
        problems.append(f"{method} {url[:120]} [{what}] -> {res.status_code} {res.text[:160]}")
    return res


@pytest.fixture
def quiet():
    """500s come back as answers, the way users would get them."""
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def _token(client, sample, role=Role.ADMIN):
    user = sample.scalar(select(User).where(User.role == role).order_by(User.id))
    return login(client, user.email, DEMO_PASSWORD)


def test_hostile_paths_and_filters(quiet, sample):
    headers, problems, rng = _token(quiet, sample), [], random.Random(1)
    before = sample.scalar(select(func.count(Employee.id)))
    for r in api_routes():
        if r.name in SKIP:
            continue
        if "{" in r.path and r.method != "DELETE":
            for value in rng.sample(PATH_VALUES, min(len(PATH_VALUES), ROUNDS + 2)):
                _send(quiet, problems, "path", r.method, r.url(value), headers, json={})
        for q in r.dependant.query_params:
            name = getattr(q, "alias", None) or q.name
            if r.method != "GET":
                continue
            for bad in rng.sample(TEXTS, ROUNDS + 1) + [-1, 0, 2**63, 10**30]:
                _send(quiet, problems, f"?{name}={bad!r:.40}", "GET", r.url(1), headers, params={name: str(bad)})
    assert not problems, f"{len(problems)} problems\n" + "\n".join(problems[:60])
    sample.expire_all()
    assert sample.scalar(select(func.count(Employee.id))) == before


def test_hostile_bodies(quiet, sample):
    api, problems = quiet.get("/openapi.json").json(), []
    admin = make_user(sample, Role.ADMIN)
    rng = random.Random(2)
    for path, operations in api["paths"].items():
        for method, op in operations.items():
            if method not in ("post", "put", "patch") or f"{method.upper()} {path.removeprefix(V1)}" in SKIP:
                continue
            content = op.get("requestBody", {}).get("content", {})
            if "application/json" not in content:
                continue
            headers = login(quiet, admin.email)  # some routes end the session
            body = _valid(api, content["application/json"]["schema"])
            for what, bad in _mutations(api, body, rng):
                url = path
                for p in op.get("parameters", []):
                    if p["in"] == "path":
                        value = _valid(api, p["schema"]) if p["schema"].get("type") != "string" else "manager"
                        url = url.replace("{" + p["name"] + "}", str(value))
                _send(quiet, problems, what, method.upper(), url, headers, json=bad)
    assert not problems, f"{len(problems)} problems\n" + "\n".join(problems[:60])
    assert sample.execute(text("SELECT count(*) FROM users")).scalar() > 5


def test_hostile_uploads(quiet, sample):
    """Files, names and form fields that are not what they claim to be, on every upload route."""
    api, problems, headers, seen = quiet.get("/openapi.json").json(), [], _token(quiet, sample), 0
    files = [("x.pdf", b"%PDF-1.4\n" + b"\x00" * 50), ("x.pdf", b""), ("x.docx", b"PK\x03\x04" + b"\x00" * 100), ("x.xlsx", b"not a zip"),
             ("x.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64), ("x.csv", b"\xff\xfe\x00\x01"), ("x.csv", b"employee_code,date\n" + b'"' * 999),
             ("../../x.pdf", b"%PDF-"), ("x.pdf\x00.exe", b"%PDF-"), ("con.txt", b"hello"), ("a" * 400 + ".pdf", b"%PDF-1.4"),
             ("x.svg", b"<svg onload=alert(1)>"), ("x.html", b"<script>alert(1)</script>"), ("noextension", b"%PDF-1.4")]
    for path, operations in api["paths"].items():
        for method, op in operations.items():
            content = op.get("requestBody", {}).get("content", {})
            if "multipart/form-data" not in content:
                continue
            seen += 1
            schema = _schema(api, content["multipart/form-data"]["schema"])
            names = [k for k, v in schema.get("properties", {}).items() if "binary" in str(v) or "octet-stream" in str(v)]
            form = {k: str(_valid(api, v)) for k, v in schema.get("properties", {}).items() if k not in names}
            url = path
            for p in op.get("parameters", []):
                url = url.replace("{" + p["name"] + "}", "1")
            for filename, data in files:
                res = _send(quiet, problems, filename[:30], method.upper(), url, headers, data=form,
                            files=[(n, (filename, data)) for n in names])
                taken = res is not None and res.status_code < 400 and not (res.json().get("failed") and not res.json().get("created"))
                assert not taken or filename.endswith((".csv", ".txt", ".pdf")), f"{url} took {filename}: {res.text}"
            for k in form:
                for bad in ("", "x" * 5000, "' OR 1=1 --", "-1", "a\x00b"):
                    _send(quiet, problems, f"{k}={bad[:20]!r}", method.upper(), url, headers, data={**form, k: bad},
                          files=[(n, ("a.pdf", b"%PDF-1.4\n%%EOF")) for n in names])
    assert seen >= 8
    assert not problems, f"{len(problems)} problems\n" + "\n".join(problems[:60])
