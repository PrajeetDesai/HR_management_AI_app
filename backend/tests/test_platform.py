"""Health, error handling, documents, privacy (DPDP), LLM wrapper, security headers."""
from __future__ import annotations

import io

import pytest

from app.core.permissions import Role
from tests.conftest import make_employee


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"
    ready = client.get("/health/ready")
    assert ready.status_code == 200 and ready.json()["checks"]["database"] == "ok"


def test_security_headers(client):
    res = client.get("/health")
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert "default-src 'none'" in res.headers["content-security-policy"]


def test_swagger_docs_enabled(client):
    assert client.get("/docs").status_code == 200
    assert "/api/v1/auth/login" in client.get("/openapi.json").json()["paths"]


def test_unhandled_error_is_friendly():
    """Unexpected exceptions return a generic message + request id, never internals."""
    from fastapi import APIRouter
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app()
    router = APIRouter()

    @router.get("/__boom")
    def _boom():
        raise RuntimeError("secret internal detail")

    app.include_router(router)
    # Put the test route ahead of the "/" static-frontend mount.
    app.router.routes.insert(0, app.router.routes.pop())
    with TestClient(app, raise_server_exceptions=False) as c:
        res = c.get("/__boom")
    assert res.status_code == 500
    body = res.json()
    assert "secret" not in body["detail"] and body["code"] == "internal_error" and body["request_id"]


# ---- Documents -------------------------------------------------------------
PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def test_document_upload_download_and_validation(client, db, auth_as):
    emp = make_employee(db)
    _, headers = auth_as(Role.HR)
    url = f"/api/v1/employees/{emp.id}/documents"

    ok = client.post(url, headers=headers, data={"category": "id_proof"},
                     files={"file": ("../../etc/passwd.pdf", io.BytesIO(PDF), "application/pdf")})
    assert ok.status_code == 201, ok.text
    doc = ok.json()
    assert doc["original_filename"] == "passwd.pdf"  # path stripped

    dl = client.get(f"/api/v1/documents/{doc['id']}/download", headers=headers)
    assert dl.status_code == 200 and dl.content == PDF

    # Disallowed extension
    bad_ext = client.post(url, headers=headers, files={"file": ("run.exe", io.BytesIO(b"MZ..."), "application/octet-stream")})
    assert bad_ext.status_code == 400 and bad_ext.json()["code"] == "invalid_file_type"
    # Content does not match extension
    fake = client.post(url, headers=headers, files={"file": ("cv.pdf", io.BytesIO(b"MZ\x90\x00binary"), "application/pdf")})
    assert fake.status_code == 400 and fake.json()["code"] == "invalid_file_content"


def test_document_size_limit(client, db, auth_as, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(type(settings), "max_upload_bytes", property(lambda self: 1024))
    emp = make_employee(db)
    _, headers = auth_as(Role.HR)
    big = PDF + b"0" * 5000
    res = client.post(f"/api/v1/employees/{emp.id}/documents", headers=headers,
                      files={"file": ("big.pdf", io.BytesIO(big), "application/pdf")})
    assert res.status_code == 400 and res.json()["code"] == "file_too_large"


def test_employee_cannot_access_other_employees_documents(client, db, auth_as):
    me, other = make_employee(db), make_employee(db)
    _, headers = auth_as(Role.EMPLOYEE, employee=me)
    assert client.get(f"/api/v1/employees/{other.id}/documents", headers=headers).status_code == 404
    assert client.get(f"/api/v1/employees/{me.id}/documents", headers=headers).status_code == 200


# ---- Privacy (DPDP) --------------------------------------------------------
def test_consent_export_and_erasure(client, db, auth_as):
    emp = make_employee(db, aadhaar_number="234567890123", phone="+91 9876543210")
    _, emp_headers = auth_as(Role.EMPLOYEE, employee=emp)
    hr_user, hr_headers = auth_as(Role.HR)

    res = client.post(f"/api/v1/privacy/consents/{emp.id}", headers=emp_headers,
                      json={"purpose": "background_verification", "granted": True})
    assert res.status_code == 200
    assert next(c for c in res.json() if c["purpose"] == "background_verification")["granted"] is True

    export = client.get("/api/v1/privacy/me/export", headers=emp_headers)
    assert export.status_code == 200 and export.json()["employee"]["aadhaar_number"] == "234567890123"

    req = client.post("/api/v1/privacy/requests", headers=emp_headers, json={"request_type": "erasure"}).json()
    done = client.post(f"/api/v1/privacy/requests/{req['id']}/resolve", headers=hr_headers,
                       json={"action": "complete", "note": "Statutory fields retained"})
    assert done.status_code == 200 and done.json()["status"] == "completed"
    db.expire_all()
    from app.models import Employee
    erased = db.get(Employee, emp.id)
    assert erased.anonymized and erased.aadhaar_number is None and erased.phone is None
    assert erased.employee_code  # retained for statutory records


# ---- LLM -------------------------------------------------------------------
def test_llm_disabled_by_default(client, auth_as):
    _, headers = auth_as(Role.HR)
    res = client.post("/api/v1/ai/generate", headers=headers, json={"prompt": "hello"})
    assert res.status_code == 503 and res.json()["code"] == "ai_disabled"


def test_llm_wrapper_dispatches_to_provider(monkeypatch):
    from app.services import llm

    monkeypatch.setattr(llm, "_ollama", lambda prompt, system, max_tokens: f"echo:{prompt}")
    assert llm.generate_text("hi", provider="ollama") == "echo:hi"
    monkeypatch.undo()

    import httpx

    from app.core.config import settings

    sent = {}  # Ollama is asked to keep the model loaded, and given the configured time

    def fake_post(url, json, timeout):
        sent.update(url=url, json=json, timeout=timeout)
        return httpx.Response(200, json={"message": {"content": " drafted "}}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    assert llm.generate_text("hi", provider="ollama", max_tokens=50) == "drafted"
    assert sent["url"].endswith("/api/chat") and sent["json"]["keep_alive"] == settings.ollama_keep_alive
    assert sent["json"]["options"] == {"num_predict": 50} and sent["timeout"] == settings.llm_timeout_seconds

    def broken(*a):
        raise ConnectionError("network down: internal host 10.0.0.5")

    monkeypatch.setattr(llm, "_openai", broken)
    with pytest.raises(llm.LLMError) as exc:
        llm.generate_text("hi", provider="openai")
    assert "10.0.0.5" not in str(exc.value)  # internals not leaked


# ---- Rate limiting ---------------------------------------------------------
def test_login_rate_limit(client):
    from app.core.rate_limit import limiter

    limiter.enabled = True
    limiter.reset()
    try:
        codes = [client.post("/api/v1/auth/login", json={"email": "x@example.com", "password": "nope"}).status_code
                 for _ in range(12)]
        assert codes[-1] == 429 and 429 not in codes[:10]
        # Health checks are exempt from limits
        assert client.get("/health").status_code == 200
    finally:
        limiter.reset()
        limiter.enabled = False


# ---- Frontend (plain HTML/CSS/JS served by FastAPI) ------------------------
def test_frontend_is_served_with_strict_csp(client):
    res = client.get("/")
    assert res.status_code == 200 and "<div id=\"app\">" in res.text
    csp = res.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp
    assert client.get("/js/app.js").status_code == 200
    assert client.get("/css/tokens.css").status_code == 200
    # API routes still win over the static mount and keep the API CSP
    assert "default-src 'none'" in client.get("/api/v1/auth/password-policy").headers["content-security-policy"]


def test_email_links_use_hash_routes():
    from app.services.notifications import app_url

    assert app_url("/approvals/12").endswith("/#/approvals/12")
