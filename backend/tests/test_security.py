"""Security review as tests: strict CSP, headers, limits, logging, encryption, audit, uploads, permissions, sessions."""
from __future__ import annotations

import io
import json
import logging
import re
import time
import zipfile
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text

from app.core.config import PROJECT_ROOT, settings
from app.core.encryption import Encrypted
from app.core.permissions import DEFAULT_PERMISSIONS, Action, Module, Role
from app.core.rate_limit import limiter
from app.db.base import Base
from app.main import app, create_app
from app.models import AuditLog, Employee, RolePermission, User
from app.models.payroll import Payslip
from app.models.relations import Grievance, SurveyResponse
from app.services.permissions import seed_default_permissions
from scripts.seed import DEMO_PASSWORD
from tests.conftest import PASSWORD, login, make_employee, make_user
from tests.routes import V1

FRONTEND = PROJECT_ROOT / "frontend"
OURS = [f for f in sorted(FRONTEND.rglob("*")) if f.suffix in (".html", ".js") and "vendor" not in f.parts
        and f.name != "swagger-ui-bundle.js"]


# ---- Strict CSP ------------------------------------------------------------------------------
@pytest.mark.parametrize("pattern,why", [
    (r"\son[a-z]+\s*=\s*[\"'`$]", "inline event handler"),
    (r"\sstyle\s*=\s*[\"'`$]", "inline style"),
    (r"<style[\s>]", "style element"),
    (r"<script(?![^>]*\ssrc=)[^>]*>", "inline script"),
    (r"(?:href|src|action)\s*=\s*[\"'`]?\s*javascript:", "javascript: address"),
    (r"\beval\(|new Function\(|setTimeout\(\s*['\"`]|setInterval\(\s*['\"`]", "code from text"),
    (r"document\.write|\.srcdoc\b|setAttribute\(\s*['\"](?:style|on[a-z]+)['\"]", "markup or handler set from script"),
    (r"(?:src|href)\s*=\s*[\"']https?://(?!localhost)", "file from another site"),
    (r"localStorage\.setItem\([^)]*[Tt]oken|sessionStorage\.setItem\([^)]*[Tt]oken", "token kept in the browser"),
])
def test_frontend_has_nothing_the_csp_would_block(pattern, why):
    assert len(OURS) > 60
    found = [f"{f.relative_to(FRONTEND)}:{i}: {line.strip()[:120]}" for f in OURS
             for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
             if re.search(pattern, line) and not line.lstrip().startswith(("*", "//", "/*"))]
    assert not found, f"{why}:\n" + "\n".join(found)


def test_html_is_only_written_through_the_escaping_helper():
    """innerHTML and friends: only dom.js (which escapes) and a few places that insert our own icons."""
    allowed = {"js/dom.js", "js/ui.js", "js/layout.js", "js/pages/auth.js", "js/pages/analytics/common.js"}
    users = {f.relative_to(FRONTEND).as_posix() for f in OURS if f.parent.name != "api-docs"
             and re.search(r"\.(innerHTML|outerHTML)\s*=|insertAdjacentHTML", f.read_text(encoding="utf-8"))}
    assert users <= allowed, users - allowed


def test_every_response_has_a_strict_csp(client):
    for path in ("/", "/js/app.js", "/css/tokens.css", "/favicon.svg", "/docs", "/no-such-file", "/api/v1/nothing", "/health",
                 "/openapi.json", "/api/v1/auth/me"):
        res = client.get(path)
        csp = res.headers["content-security-policy"]
        assert "unsafe" not in csp and "*" not in csp and "http" not in csp, path
        assert "frame-ancestors 'none'" in csp and "default-src" in csp
        assert res.headers["x-content-type-options"] == "nosniff" and res.headers["x-frame-options"] == "DENY"
        assert res.headers["x-request-id"]
    assert client.get("/api/v1/auth/password-policy").headers["cache-control"] == "no-store"
    assert "server" not in client.get("/").headers


def test_app_files_are_checked_before_use_so_an_update_shows_at_once(client):
    for path in ("/", "/js/app.js", "/css/modern.css", "/img/photos/team.webp"):
        res = client.get(path)
        assert res.status_code == 200 and res.headers["cache-control"] == "no-cache" and res.headers["etag"], path
        assert "x-app-version" not in res.headers
        assert client.get(path, headers={"If-None-Match": res.headers["etag"]}).status_code == 304, path  # unchanged: nothing re-sent
    api = client.get("/api/v1/auth/password-policy")
    assert api.headers["cache-control"] == "no-store" and re.fullmatch(r"[0-9a-f]{12}", api.headers["x-app-version"])


def test_the_app_version_changes_when_a_frontend_file_changes(tmp_path, monkeypatch):
    from app.core import middleware

    (tmp_path / "js").mkdir()
    (tmp_path / "js" / "app.js").write_text("one")
    monkeypatch.setattr(settings, "frontend_dir", tmp_path)
    monkeypatch.setattr(middleware, "_version", ("", -1e9))
    first = middleware.frontend_version()
    assert middleware.frontend_version() == first
    (tmp_path / "js" / "app.js").write_text("two!")
    monkeypatch.setattr(middleware, "_version", ("", -1e9))  # instead of waiting 5 seconds
    assert middleware.frontend_version() != first


def test_file_addresses_carry_the_app_version_so_a_browser_never_mixes_old_and_new_files(client):
    # A browser that kept old modules for hours mixed them with new ones, and the app did not start at all.
    page = client.get("/")
    version = client.get("/api/v1/auth/password-policy").headers["x-app-version"]
    files = [ref for ref in re.findall(r'(?:href|src)="([^"]+)"', page.text) if ref != "favicon.svg"]
    assert f"v/{version}/js/app.js" in files and f"v/{version}/css/modern.css" in files and f"v/{version}/js/boot-check.js" in files
    assert all(ref.startswith(f"v/{version}/") for ref in files), files  # every CSS and JS file
    assert client.get("/index.html").text == page.text
    for ref in files:
        res = client.get(f"/{ref}")
        assert res.status_code == 200 and res.headers["cache-control"] == "no-cache" and res.headers["etag"], ref
    photo = client.get(f"/v/{version}/img/photos/wallpaper-light.webp")  # the CSS names it as ../img/photos/...
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/webp"
    assert client.get("/v/0123456789ab/js/app.js").status_code == 200  # a page still open after an update
    assert client.get(f"/v/{version}/api/v1/auth/password-policy").status_code == 404  # files only, never the API


def test_every_photo_is_credited_used_and_served_as_an_image(client):
    root = settings.frontend_dir
    photos = root / "img" / "photos"
    files = {p.name for p in photos.iterdir() if p.suffix == ".webp"}
    assert {p.name for p in photos.iterdir()} - files == {"CREDITS.md"}
    credited = set(re.findall(r"^\| ([\w-]+\.webp) \|", (photos / "CREDITS.md").read_text(encoding="utf-8"), re.M))
    code = "".join(p.read_text(encoding="utf-8") for p in [*root.glob("css/*.css"), *root.glob("js/**/*.js"), root / "index.html"])
    used = set(re.findall(r"img/photos/([\w-]+\.webp)", code))
    assert files == credited == used  # no photo without its credit line, none unused, none missing
    for name in ("wallpaper-light.webp", "wallpaper-dark.webp"):  # the background photo of the whole app
        res = client.get(f"/img/photos/{name}")
        assert res.status_code == 200 and res.headers["content-type"] == "image/webp" and len(res.content) < 400_000, name


def test_api_docs_are_off_in_production(monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    c = TestClient(create_app())  # (not started: production settings are checked when it starts)
    for path in ("/docs", "/openapi.json", "/redoc"):
        assert c.get(path).status_code == 404, path
    assert "max-age" in c.get("/").headers["strict-transport-security"]
    monkeypatch.setattr(settings, "cookie_secure", False)
    with pytest.raises(RuntimeError, match="COOKIE_SECURE"), TestClient(create_app()):
        pass


# ---- Limits ----------------------------------------------------------------------------------
def test_request_bodies_are_limited(client, auth_as):
    _, headers = auth_as(Role.HR)
    big = json.dumps({"text": "x" * (settings.max_json_kb * 1024 + 10)})
    for kw in ({"content": big}, {"content": iter([big.encode()[:700_000], big.encode()[700_000:]])}):  # with and without a length
        res = client.post(f"{V1}/approvals", headers={**headers, "Content-Type": "application/json"}, **kw)
        assert res.status_code == 413 and "too large" in res.json()["detail"], res.text
        assert res.json()["request_id"] == res.headers["x-request-id"] and "content-security-policy" in res.headers
    emp = make_employee_id(headers, client)
    res = client.post(f"{V1}/employees/{emp}/documents", headers=headers,
                      files={"file": ("a.pdf", io.BytesIO(b"%PDF-1.4" + b"0" * (settings.max_upload_bytes + 10)))})
    assert res.status_code in (400, 413) and res.json()["request_id"]


def make_employee_id(headers, client):
    res = client.post(f"{V1}/employees", headers=headers, json={"employee_code": "SEC1", "first_name": "Sec", "last_name": "Urity",
                                                               "email": "sec@example.com", "joining_date": "2024-01-01"})
    assert res.status_code == 201, res.text
    return res.json()["id"]


@pytest.mark.parametrize("body", ['{"a": NaN}', '{"a": Infinity}', '{"a": -Infinity}', "[" * 5000, '{"a":' * 3000 + "1" + "}" * 3000, "{", "\xff"])
def test_odd_json_is_refused_politely(client, auth_as, body):
    _, headers = auth_as(Role.HR)
    res = client.post(f"{V1}/approvals", content=body.encode("latin-1"), headers={**headers, "Content-Type": "application/json"})
    assert res.status_code in (400, 422) and res.json()["request_id"]


def test_requests_are_counted_per_person_not_per_office(client, db, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_default", "5/minute")
    a, b = (login(client, make_user(db, Role.EMPLOYEE, employee=make_employee(db)).email) for _ in range(2))
    limiter.enabled = True
    limiter.reset()
    try:
        codes = [client.get(f"{V1}/auth/me", headers=a).status_code for _ in range(7)]
        assert codes == [200] * 5 + [429] * 2
        blocked = client.get(f"{V1}/auth/me", headers=a)
        assert blocked.headers["retry-after"] and "slow down" in blocked.json()["detail"] and blocked.json()["request_id"]
        assert client.get(f"{V1}/auth/me", headers=b).status_code == 200  # same address, different person
        assert client.get("/health").status_code == 200 and client.get("/").status_code == 200
    finally:
        limiter.reset()
        limiter.enabled = False


# ---- Errors and logging ----------------------------------------------------------------------
def test_unexpected_errors_are_logged_with_the_reference_the_user_sees(auth_as, monkeypatch, caplog):
    from app.api.routes import misc

    _, headers = auth_as(Role.HR)

    def broken(*a, **k):
        raise RuntimeError("SELECT secret FROM vault at C:/hrms/app.py")

    monkeypatch.setattr(misc, "unread_count", broken, raising=False)
    monkeypatch.setattr("app.services.notifications.unread_count", broken, raising=False)
    with TestClient(app, raise_server_exceptions=False) as c, caplog.at_level(logging.ERROR):
        res = c.get(f"{V1}/notifications/unread-count", headers={**headers, "X-Request-ID": "abc12345-reference"})
    assert res.status_code == 500 and res.headers["x-request-id"] == "abc12345-reference"
    body = res.json()
    assert body["request_id"] == "abc12345-reference" and body["code"] == "internal_error"
    assert "secret" not in res.text and "RuntimeError" not in res.text and "C:/" not in res.text
    record = next(r for r in caplog.records if r.name == "app.errors")
    assert record.exc_info and "secret" in str(record.exc_info[1])


def test_every_kind_of_error_has_a_friendly_message_and_a_reference(client, auth_as):
    _, hr = auth_as(Role.HR)
    _, emp = auth_as(Role.EMPLOYEE)
    for res, status in ((client.get(f"{V1}/auth/me"), 401), (client.get(f"{V1}/users", headers=emp), 403),
                        (client.get(f"{V1}/employees/999999", headers=hr), 404), (client.get(f"{V1}/nothing-here", headers=hr), 404),
                        (client.delete(f"{V1}/auth/me", headers=hr), 405), (client.post(f"{V1}/employees", headers=hr, json={}), 422),
                        (client.post(f"{V1}/employees", headers=hr, content="{", ), 422)):
        assert res.status_code == status, res.text
        body = res.json()
        assert len(body["detail"]) > 10 and body["request_id"] == res.headers["x-request-id"], res.text
        assert not re.search(r"traceback|sqlalchemy|pydantic|\.py\b", res.text, re.I)


def test_errors_in_the_browser_reach_the_server_log(client, auth_as, caplog):
    _, headers = auth_as(Role.EMPLOYEE)
    report = {"message": "x is not a function\nforged line", "page": "#/employees", "source": "app.js:12", "stack": "at draw"}
    assert client.post(f"{V1}/client-errors", json=report).status_code == 401
    with caplog.at_level(logging.WARNING):
        res = client.post(f"{V1}/client-errors", json=report, headers=headers)
    assert res.status_code == 204 and res.headers["x-request-id"]
    record = next(r for r in caplog.records if r.name == "hrms.browser")
    assert "x is not a function" in record.getMessage() and "\n" not in record.getMessage()
    assert client.post(f"{V1}/client-errors", json=report | {"message": "x" * 301}, headers=headers).status_code == 422


def test_database_errors_in_the_log_show_no_values(auth_as, monkeypatch, caplog):
    _, headers = auth_as(Role.HR)
    value = "@".join(["private", "example.com"])
    monkeypatch.setattr("app.services.notifications.unread_count",
                        lambda db, user_id: db.scalar(text("SELECT nothing FROM employees WHERE email = :e"), {"e": value}))
    with TestClient(app, raise_server_exceptions=False) as c, caplog.at_level(logging.ERROR):
        assert c.get(f"{V1}/notifications/unread-count", headers=headers).status_code == 500
    record = next(r for r in caplog.records if r.name == "app.errors")
    shown = logging.Formatter().formatException(record.exc_info)
    assert "SELECT nothing" in shown and value not in shown


def test_field_messages_are_written_for_people(client, auth_as):
    _, hr = auth_as(Role.HR)
    res = client.post(f"{V1}/employees", headers=hr, json={"first_name": "", "last_name": "x" * 500, "email": "nope", "joining_date": "soon",
                                                           "manager_id": "x", "gender": "cat", "pan_number": "123"})
    found = {e["field"]: e["message"] for e in res.json()["errors"]}
    assert found["first_name"] == "This is required." and found["joining_date"] == "Enter a valid date."
    assert found["manager_id"] == "Enter a whole number." and found["last_name"].startswith("Keep this to ")
    assert {"email", "gender", "pan_number"} <= set(found)
    assert not [m for m in found.values() if re.search(r"input should|value error|string should|valid (string|integer)", m, re.I)], found


# ---- Encryption and masking ------------------------------------------------------------------
def test_sensitive_values_are_encrypted_in_the_database(sample):
    """Every encrypted column, over the whole sample database, read as raw text."""
    checked = 0
    for mapper in Base.registry.mappers:
        for attr in mapper.column_attrs:
            column = attr.columns[0]
            if isinstance(column.type, Encrypted):
                rows = sample.execute(text(f"SELECT {column.name} FROM {column.table.name} WHERE {column.name} IS NOT NULL LIMIT 50")).scalars().all()
                assert all(r.startswith("gAAAA") for r in rows), f"{column.table.name}.{column.name} is readable"
                checked += bool(rows)
    assert checked >= 14
    raw = "\n".join(str(tuple(r)) for t in ("employees", "pay_profiles", "pay_payslips", "er_increments", "rec_offers", "onb_joiners",
                                            "ex_settlements", "approval_requests")
                    for r in sample.execute(text(f"SELECT * FROM {t}")).all())
    e = sample.scalar(select(Employee).where(Employee.aadhaar_number.is_not(None)))
    slip = sample.scalar(select(Payslip).where(Payslip.amounts.is_not(None)))
    for secret in (e.aadhaar_number, e.pan_number, e.bank_account_number, str(slip.gross)):
        assert secret and secret not in raw


def test_sensitive_values_never_reach_the_audit_log(sample):
    values = set()
    for e in sample.scalars(select(Employee)):
        values |= {e.aadhaar_number, e.pan_number, e.bank_account_number}
    log = "\n".join(json.dumps([a.old_values, a.new_values]) for a in sample.scalars(select(AuditLog)))
    assert len(log) > 10_000
    assert not [v for v in values if v and v in log]


def test_reveals_are_recorded(client, db, auth_as):
    user, hr = auth_as(Role.HR)
    emp = make_employee(db, aadhaar_number="234567890123", pan_number="ABCDE1234F")
    assert "234567890123" not in client.get(f"{V1}/employees/{emp.id}", headers=hr).text
    assert "234567890123" in client.get(f"{V1}/employees/{emp.id}?reveal=true", headers=hr).text
    log = db.scalar(select(AuditLog).where(AuditLog.action == "view_sensitive", AuditLog.entity_id == str(emp.id)).order_by(AuditLog.id.desc()))
    assert log and log.user_id == user.id and log.request_id and "234567890123" not in json.dumps(log.new_values)
    _, mgr = auth_as(Role.MANAGER)
    assert client.get(f"{V1}/employees/{emp.id}?reveal=true", headers=mgr).status_code in (403, 404)


def test_pay_is_hidden_from_managers_and_viewing_it_is_recorded(client, sample):
    hr = sample.scalar(select(User).where(User.role == Role.HR))
    manager = sample.scalar(select(User).where(User.role == Role.MANAGER, User.employee_id.is_not(None)))
    run_id = sample.scalar(text("SELECT id FROM pay_runs ORDER BY id DESC"))
    hr_h, mgr_h = login(client, hr.email, DEMO_PASSWORD), login(client, manager.email, DEMO_PASSWORD)
    assert client.get(f"{V1}/payroll/runs/{run_id}/payslips", headers=mgr_h).status_code in (403, 404)
    before = sample.scalar(text("SELECT count(*) FROM audit_logs WHERE action = 'view_sensitive'"))
    page = client.get(f"{V1}/payroll/runs/{run_id}/payslips", headers=hr_h).json()
    assert page["total"] >= len(page["items"]) > 0
    sample.expire_all()
    assert sample.scalar(text("SELECT count(*) FROM audit_logs WHERE action = 'view_sensitive'")) == before + 1
    profiles = client.get(f"{V1}/attendance/profiles", headers=hr_h).json()["items"]
    uans = [p["uan"] for p in profiles if p.get("uan")]
    assert uans and all("X" in u for u in uans)  # masked in lists
    full = client.get(f"{V1}/attendance/profiles/{next(p for p in profiles if p.get('uan'))['employee']['id']}", headers=hr_h).json()
    assert "X" not in full["uan"]


def test_key_rotation_re_encrypts_every_column(sample, monkeypatch):
    from cryptography.fernet import Fernet

    from app.core import encryption
    from scripts import rotate_encryption_key as rotation

    old, new = settings.field_encryption_keys, Fernet.generate_key().decode()
    e = sample.scalar(select(Employee).where(Employee.aadhaar_number.is_not(None)))
    expected = e.aadhaar_number
    assert {"employees", "pay_payslips", "pay_profiles", "rec_offers", "ex_settlements", "approval_requests"} <= set(rotation.encrypted_columns())
    try:
        monkeypatch.setattr(settings, "field_encryption_keys", f"{new},{old}")
        encryption._fernet.cache_clear()
        assert rotation.rotate(sample) > 500
        sample.commit()
        sample.expire_all()
        monkeypatch.setattr(settings, "field_encryption_keys", new)  # the old key is gone
        encryption._fernet.cache_clear()
        assert sample.get(Employee, e.id).aadhaar_number == expected
        assert sample.scalar(select(Payslip).limit(1)).net_pay > 0
    finally:
        monkeypatch.setattr(settings, "field_encryption_keys", old)
        encryption._fernet.cache_clear()


# ---- Anonymous features ----------------------------------------------------------------------
def test_anonymous_reports_leave_no_trace(client, db, auth_as, caplog):
    user, headers = auth_as(Role.EMPLOYEE, employee=make_employee(db))
    with caplog.at_level(logging.INFO):
        res = client.post(f"{V1}/relations/grievances", headers=headers, json={
            "subject": "Anonymous matter", "description": "Something I would rather report without my name.", "anonymous": True})
    assert res.status_code == 201, res.text
    g = db.get(Grievance, res.json()["id"])
    assert g.anonymous and g.employee_id is None
    for a in db.scalars(select(AuditLog).where(AuditLog.entity_type == "er_grievances", AuditLog.entity_id == str(g.id))):
        assert (a.user_id, a.user_email, a.ip_address, a.request_id) == (None, None, None, None)
        assert g.reporter_key not in json.dumps(a.new_values)
    line = next(r for r in caplog.records if r.name == "app.request" and "grievances" in r.getMessage())
    assert user.email not in str(line.__dict__) and getattr(line, "client_ip", None) is None and getattr(line, "user_id", None) in (None, "")


def test_anonymous_survey_answers_hold_no_person(sample):
    rows = sample.scalars(select(SurveyResponse)).all()
    assert rows and any(r.employee_id is None for r in rows)
    for r in rows:
        assert len(r.respondent_key) == 64  # a one-way key


# ---- Uploads ---------------------------------------------------------------------------------
def office(parts: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in {"[Content_Types].xml": b"<Types/>", **parts}.items():
            zf.writestr(name, data)
    return buf.getvalue()


PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


@pytest.mark.parametrize("name,data", [
    ("evil.exe", b"MZ" + b"\x00" * 64), ("evil.svg", b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>"), ("evil.html", b"<script>1</script>"),
    ("evil.pdf", b"MZ" + b"\x00" * 64), ("evil.png", b"<script>alert(1)</script>"), ("evil.jpg", b"\x89PNG\r\n\x1a\n" + b"\x00" * 30),
    ("macro.docx", office({"word/document.xml": b"<w/>", "word/vbaProject.bin": b"x"})), ("not-word.docx", office({"readme.txt": b"hi"})),
    ("bomb.docx", office({"word/document.xml": b"0" * 120_000_000})), ("slip.docx", office({"word/document.xml": b"<w/>", "../../x": b"1"})),
    ("sheet.xlsm", office({"xl/workbook.xml": b"<w/>"})), ("empty.pdf", b""), ("no-extension", PDF),
])
def test_dangerous_files_are_refused(client, db, auth_as, name, data):
    emp = make_employee(db)
    _, headers = auth_as(Role.HR)
    res = client.post(f"{V1}/employees/{emp.id}/documents", headers=headers, files={"file": (name, io.BytesIO(data))})
    assert res.status_code == 400, f"{name}: {res.status_code} {res.text}"
    assert client.get(f"{V1}/employees/{emp.id}/documents", headers=headers).json() in ([], {"items": []})


def test_downloads_are_attachments_with_a_safe_name(client, db, auth_as):
    emp = make_employee(db)
    _, headers = auth_as(Role.HR)
    doc = client.post(f"{V1}/employees/{emp.id}/documents", headers=headers,
                      files={"file": ('..\\..\\a"b\r\nSet-Cookie: x=1.pdf', io.BytesIO(PDF))})
    assert doc.status_code in (201, 400), doc.text
    doc = client.post(f"{V1}/employees/{emp.id}/documents", headers=headers, files={"file": ("résumé <b>.pdf", io.BytesIO(PDF))}).json()
    res = client.get(f"{V1}/documents/{doc['id']}/download", headers=headers)
    assert res.headers["content-disposition"].startswith("attachment") and "set-cookie" not in res.headers
    assert res.headers["content-type"] == "application/pdf" and "<" not in res.headers["content-disposition"]
    stored = [f.name for f in Path(settings.upload_dir).rglob("*") if f.is_file()]
    assert all(re.fullmatch(r"[0-9a-f]{32}\.[a-z0-9]+", n) for n in stored if n.endswith(".pdf"))  # never the name it was sent with


def test_csv_exports_cannot_run_formulas(client, db, auth_as):
    from app.models.recruitment import Candidate

    _, headers = auth_as(Role.HR)
    db.add(Candidate(full_name="=HYPERLINK(1)", email="f@example.com", source="Other", skills=[], current_company="+cmd|' /C calc'!A0"))
    db.commit()
    body = client.get(f"{V1}/recruitment/candidates/export", headers=headers)
    if body.status_code == 404:
        body = client.get(f"{V1}/recruitment/candidates/export.csv", headers=headers)
    assert body.status_code == 200, body.text
    cells = re.split(r'[,\r\n]+', body.content.decode("utf-8-sig"))
    assert not [c for c in cells if c.lstrip('"').startswith(("=", "+cmd", "@", "-cmd"))]


# ---- Whose records ----------------------------------------------------------------------------
def test_other_peoples_documents_are_for_hr_only(client, db, auth_as):
    """A scanned Aadhaar or payslip shows in clear what the pages mask."""
    boss = make_employee(db)
    report = make_employee(db, manager=boss)
    (_, hr), (_, manager), (_, employee) = auth_as(Role.HR), auth_as(Role.MANAGER, employee=boss), auth_as(Role.EMPLOYEE, employee=report)

    def send(headers, who):
        return client.post(f"{V1}/employees/{who.id}/documents", headers=headers, data={"category": "id_proof"}, files={"file": ("aadhaar.pdf", io.BytesIO(PDF))})

    doc = send(employee, report).json()
    for headers, status in ((employee, 200), (hr, 200), (manager, 403)):
        assert client.get(f"{V1}/employees/{report.id}/documents", headers=headers).status_code == status
        assert client.get(f"{V1}/documents/{doc['id']}/download", headers=headers).status_code == status
    assert send(manager, report).status_code == 403 and send(manager, boss).status_code == 201
    assert client.delete(f"{V1}/documents/{doc['id']}", headers=manager).status_code == 403


def test_managers_have_the_privacy_rights_of_every_employee(client, db, auth_as):
    boss = make_employee(db)
    report = make_employee(db, manager=boss)
    _, manager = auth_as(Role.MANAGER, employee=boss)
    assert client.get(f"{V1}/privacy/consents/{boss.id}", headers=manager).status_code == 200
    assert client.post(f"{V1}/privacy/consents/{boss.id}", headers=manager, json={"purpose": "analytics", "granted": False}).status_code in (200, 400)
    assert client.get(f"{V1}/privacy/me/export", headers=manager).json()["employee"]["employee_code"] == boss.employee_code
    assert client.post(f"{V1}/privacy/requests", headers=manager, json={"request_type": "erasure"}).status_code == 201
    # their own only
    assert client.get(f"{V1}/privacy/consents/{report.id}", headers=manager).status_code == 403
    assert client.post(f"{V1}/privacy/consents/{report.id}", headers=manager, json={"purpose": "analytics", "granted": True}).status_code == 403
    assert client.get(f"{V1}/privacy/employees/{report.id}/export", headers=manager).status_code == 403
    assert client.post(f"{V1}/privacy/requests", headers=manager, json={"request_type": "erasure", "employee_id": report.id}).status_code == 403
    assert client.get(f"{V1}/privacy/requests", headers=manager).json()["total"] == 1


# ---- Permissions and sessions ----------------------------------------------------------------
def test_removed_permissions_stay_removed_after_a_restart(db):
    row = db.scalar(select(RolePermission).where(RolePermission.role == "hr", RolePermission.module == "users", RolePermission.action == "create"))
    db.delete(row)
    db.commit()
    seed_default_permissions(db)
    db.commit()
    granted = {(p.module, p.action) for p in db.scalars(select(RolePermission).where(RolePermission.role == "hr"))}
    assert ("users", "create") not in granted and ("users", "view") in granted
    seed_default_permissions(db, reset=True)
    db.commit()
    granted = {(p.module, p.action) for p in db.scalars(select(RolePermission).where(RolePermission.role == "hr"))}
    assert granted == {(m.value, a.value) for m, actions in DEFAULT_PERMISSIONS[Role.HR].items() for a in actions}


def test_admin_cannot_be_locked_out(client, auth_as):
    _, headers = auth_as(Role.ADMIN)
    client.put(f"{V1}/roles/admin/permissions", headers=headers, json={"permissions": {}})
    assert client.get(f"{V1}/users", headers=headers).status_code == 200


def test_sessions_end_when_the_password_or_the_account_changes(client, db, auth_as):
    admin, admin_h = auth_as(Role.ADMIN)
    user, headers = auth_as(Role.EMPLOYEE, employee=make_employee(db))
    assert client.get(f"{V1}/auth/me", headers=headers).status_code == 200
    time.sleep(1.1)  # tokens carry whole seconds
    res = client.post(f"{V1}/auth/change-password", headers=headers, json={"current_password": PASSWORD, "new_password": "An0ther!Passw0rd"})
    assert res.status_code in (200, 204), res.text
    assert client.get(f"{V1}/auth/me", headers=headers).status_code == 401  # the old token is dead
    fresh = login(client, user.email, "An0ther!Passw0rd")
    assert client.get(f"{V1}/auth/me", headers=fresh).status_code == 200
    assert client.patch(f"{V1}/users/{user.id}", headers=admin_h, json={"is_active": False}).status_code == 200
    assert client.get(f"{V1}/auth/me", headers=fresh).status_code == 401


def test_changing_a_role_takes_effect_at_once(client, db, auth_as):
    _, admin_h = auth_as(Role.ADMIN)
    user, headers = auth_as(Role.HR, employee=make_employee(db))
    assert client.get(f"{V1}/users", headers=headers).status_code == 200
    assert client.patch(f"{V1}/users/{user.id}", headers=admin_h, json={"role": "employee"}).status_code == 200
    assert client.get(f"{V1}/users", headers=headers).status_code in (401, 403)


def test_sql_is_never_run_from_input(client, sample):
    headers = login(client, sample.scalar(select(User).where(User.role == Role.HR)).email, DEMO_PASSWORD)
    total = client.get(f"{V1}/employees", headers=headers).json()["total"]
    for attack in ("' OR '1'='1", "%' OR 1=1 --", "\" OR \"\"=\"", "_", "%"):
        res = client.get(f"{V1}/employees", headers=headers, params={"search": attack})
        assert res.status_code == 200 and res.json()["total"] < total, f"{attack!r} matched everybody"
    for sort in ("id; DROP TABLE users", "(SELECT 1)", "hashed_password"):
        assert client.get(f"{V1}/employees", headers=headers, params={"sort": sort, "sort_by": sort}).status_code in (200, 400, 422)
    assert inspect(sample.get_bind()).has_table("users")


def test_what_people_type_is_shown_as_text(client, db, auth_as):
    """Markup is refused in short fields and stored as plain text in long ones (the pages escape it, see dom.js)."""
    _, hr = auth_as(Role.HR)
    attack = "<img src=x onerror=alert(1)>"
    assert client.post(f"{V1}/employees", headers=hr, json={"employee_code": "X1", "first_name": attack, "last_name": "A",
                                                           "email": "x1@example.com", "joining_date": date.today().isoformat()}).status_code == 422
    res = client.post(f"{V1}/approvals", headers=hr, json={"workflow_code": "leave_request", "entity_type": "manual_request",
                                                          "entity_id": "1", "title": attack})
    assert res.status_code in (400, 422)
    dom = (FRONTEND / "js/dom.js").read_text(encoding="utf-8")
    for ch in ("&amp;", "&lt;", "&gt;", "&quot;", "&#39;", "&#96;"):
        assert ch in dom


def test_permission_matrix_covers_sensitive_actions():
    for module in (Module.EMPLOYEES, Module.ATTENDANCE_PAYROLL, Module.COMPLIANCE_EXIT, Module.ONBOARDING):
        for role in (Role.MANAGER, Role.EMPLOYEE):
            assert Action.VIEW_SENSITIVE not in DEFAULT_PERMISSIONS[role].get(module, ())
            assert Action.EXPORT not in DEFAULT_PERMISSIONS[role].get(module, ())
            assert Action.DELETE not in DEFAULT_PERMISSIONS[role].get(module, ())
