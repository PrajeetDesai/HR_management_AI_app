"""Onboarding: document matching, employee codes, Joined -> onboarding, employee creation, completion, permissions."""
from __future__ import annotations

import io
import re
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text

from app.core.permissions import Role
from app.models import (
    Application, AuditLog, Candidate, Employee, EmployeeDocument, Job, Offer, Onboarding, User,
)
from app.services import app_settings
from app.services.onboarding import codes, verification
from tests.conftest import login, make_employee, make_user

O = "/api/v1/onboarding"
R = "/api/v1/recruitment"


def aadhaar(base: str = "23456789012") -> str:
    """A 12-digit number with a valid Verhoeff check digit."""
    return base + verification.verhoeff_check_digit(base)


AADHAAR = aadhaar()
PAN = "ABCPN1234K"


def make_pdf(lines: list[str]) -> bytes:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for line in lines:
        pdf.cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def aadhaar_pdf(name="Kavya Nair", dob="14/03/1994", number=AADHAAR) -> bytes:
    return make_pdf(["Government of India", name, f"DOB: {dob}", "Female", f"{number[:4]} {number[4:8]} {number[8:]}"])


def pan_pdf(name="KAVYA NAIR", pan=PAN, dob="14/03/1994") -> bytes:
    return make_pdf(["INCOME TAX DEPARTMENT", name, "Permanent Account Number", pan, dob])


def letter_pdf(name="Kavya Nair", title="Bachelor of Technology") -> bytes:
    return make_pdf(["This is to certify that", name, f"has been awarded the degree of {title}", "with first class."])


PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00"
       b"\x0cIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x35\x81\x84\x00\x00\x00\x00IEND\xaeB`\x82")


@pytest.fixture
def team(db, client):
    hr = make_user(db, Role.HR)
    manager_emp = make_employee(db, first_name="Vikram", last_name="Mehta")
    manager = make_user(db, Role.MANAGER, employee=manager_emp)
    other_mgr = make_user(db, Role.MANAGER)
    admin = make_user(db, Role.ADMIN)
    employee = make_user(db, Role.EMPLOYEE)
    return {"hr": (hr, login(client, hr.email)), "manager": (manager, login(client, manager.email)),
            "other_manager": (other_mgr, login(client, other_mgr.email)), "admin": (admin, login(client, admin.email)),
            "employee": (employee, login(client, employee.email)), "manager_emp": manager_emp}


def new_joiner(client, headers, **overrides) -> dict:
    body = {"full_name": "Kavya Nair", "email": "kavya.nair@example.com", "phone": "9876543210", "date_of_birth": "1994-03-14",
            "gender": "female", "designation": "Senior Python Developer", "joining_date": date.today().isoformat(),
            "annual_ctc": 3000000, "aadhaar_number": AADHAAR, "pan_number": PAN, "requires_experience_letter": False, **overrides}
    res = client.post(O, headers=headers, json=body)
    assert res.status_code == 201, res.text
    return res.json()


def upload(client, headers, onb_id: int, doc_type: str, data: bytes, name: str = "doc.pdf") -> dict:
    res = client.post(f"{O}/{onb_id}/documents", headers=headers, files={"file": (name, data)}, data={"doc_type": doc_type})
    assert res.status_code == 201, res.text
    return res.json()


def checks(doc: dict) -> dict:
    return {c["key"]: c["status"] for c in doc["checks"]}


# ---- Verification helpers -------------------------------------------------------------
def test_verhoeff_and_id_formats():
    assert verification.verhoeff_check_digit("236") == "3" and verification.verhoeff_valid("2363")
    assert not verification.verhoeff_valid("2364")
    assert verification.aadhaar_problem(AADHAAR) is None
    assert "checksum" in verification.aadhaar_problem(AADHAAR[:-1] + str((int(AADHAAR[-1]) + 1) % 10))
    assert "12 digits" in verification.aadhaar_problem("123456789012")  # can't start with 1
    assert verification.pan_problem(PAN) is None
    assert "ABCDE1234F" in verification.pan_problem("ABC1234")
    assert "company" in verification.pan_problem("ABCCN1234K")  # 4th letter C = company, not a person


def test_name_and_dob_matching():
    assert verification.check_name("Kavya Nair", "Name: KAVYA NAIR\nDOB 14-03-1994").status == "pass"
    assert verification.check_name("Kavya Nair", "Kavya Nayar").status in ("pass", "warn")  # small spelling difference
    assert verification.check_name("Kavya Nair", "Rahul Verma\nGovernment of India").status == "fail"
    dob = date(1994, 3, 14)
    for txt in ("DOB: 14/03/1994", "Date of Birth 1994-03-14", "14 Mar 1994", "Year of Birth : 1994"):
        assert verification.check_dob(dob, txt).status == "pass", txt
    assert verification.check_dob(dob, "DOB: 15/03/1994").status == "fail"
    assert verification.check_dob(None, "DOB: 14/03/1994").status == "manual"


def test_aadhaar_and_pan_checks_mask_numbers():
    other = aadhaar("98765432101")
    c = verification.check_aadhaar(AADHAAR, f"{other[:4]} {other[4:8]} {other[8:]}")
    assert c.status == "fail" and AADHAAR not in c.detail and other not in c.detail and other[-4:] in c.detail
    assert verification.check_aadhaar(AADHAAR, f"XXXX XXXX {AADHAAR[-4:]}").status == "pass"  # masked e-Aadhaar
    assert verification.check_aadhaar(AADHAAR, "1234 5678 9012").status == "manual"  # starts with 1: not an Aadhaar
    assert verification.check_pan(PAN, "PAN ABCPN1234K").status == "pass"
    assert verification.check_pan(PAN, "PAN ZZZPZ9999Z").status == "fail"
    shown = verification.mask_ids(f"Aadhaar {AADHAAR} PAN {PAN}")
    assert AADHAAR not in shown and PAN not in shown


def test_images_without_tesseract_ask_for_manual_check(monkeypatch):
    monkeypatch.setattr(verification, "ocr_available", lambda: False)
    ex = verification.extract_text("card.png", PNG)
    assert ex.method == "none" and "OCR not available" in ex.note
    result = verification.run_checks("aadhaar", ex, verification.Expected("Kavya Nair"))
    assert result[0]["status"] == "manual" and "OCR not available" in result[0]["detail"]


def test_images_use_tesseract_when_installed(monkeypatch):
    monkeypatch.setattr(verification, "ocr_available", lambda: True)
    monkeypatch.setattr(verification, "_ocr_image", lambda img: f"Kavya Nair\nDOB: 14/03/1994\n{AADHAAR}")
    ex = verification.extract_text("card.jpg", PNG)
    assert ex.method == "ocr"
    got = {c["key"]: c["status"] for c in verification.run_checks(
        "aadhaar", ex, verification.Expected("Kavya Nair", date(1994, 3, 14), AADHAAR))}
    assert got == {"name": "pass", "dob": "pass", "aadhaar": "pass"}


def test_docx_and_text_pdfs_are_read():
    import docx

    d = docx.Document()
    d.add_paragraph("Experience letter: Kavya Nair worked with us from 2016 to 2024.")
    buf = io.BytesIO()
    d.save(buf)
    assert "Kavya Nair" in verification.extract_text("letter.docx", buf.getvalue()).text
    ex = verification.extract_text("aadhaar.pdf", aadhaar_pdf())
    assert ex.method == "pdf_text" and "Kavya Nair" in ex.text


# ---- Employee codes --------------------------------------------------------------------
def test_employee_code_format_and_sequence(db):
    assert codes.next_code(db, year=2026) == "EMP-2026-0001"
    make_employee(db, employee_code="EMP-2026-0001")
    make_employee(db, employee_code="EMP-2026-0007")
    make_employee(db, employee_code="EMP-2025-0042")  # other years don't count
    assert codes.next_code(db, year=2026) == "EMP-2026-0008"
    assert codes.next_code(db, year=2027) == "EMP-2027-0001"  # restarts each year
    app_settings.put(db, codes.KEY, codes.validate_format({"prefix": "gh", "separator": "", "year": "YY", "digits": 3}))
    assert codes.next_code(db, year=2026) == "GH26001"
    app_settings.put(db, codes.KEY, codes.validate_format({"prefix": "ACME", "separator": "/", "year": "none", "digits": 5}))
    assert codes.next_code(db, year=2026) == "ACME/00001"
    with pytest.raises(ValueError):
        codes.validate_format({"prefix": "EMP!", "digits": 4})


def test_code_format_is_admin_setting(client, team):
    _, admin = team["admin"]
    _, hr = team["hr"]
    assert client.get("/api/v1/settings/employee-code", headers=hr).json()["example"].startswith("EMP-")
    body = {"prefix": "GH", "separator": "-", "year": "YY", "digits": 4}
    assert client.put("/api/v1/settings/employee-code", headers=hr, json=body).status_code == 403  # HR lacks settings.update
    out = client.put("/api/v1/settings/employee-code", headers=admin, json=body).json()
    assert out["example"] == f"GH-{date.today().year % 100:02d}-0001" and out["next_code"].startswith("GH-")
    assert client.put("/api/v1/settings/employee-code", headers=admin, json={**body, "prefix": "G H"}).status_code == 400


# ---- Recruitment "Joined" -> onboarding --------------------------------------------------
def test_joined_candidate_gets_an_onboarding_record(client, db, team):
    hr_user, hr = team["hr"]
    manager_user, _ = team["manager"]
    job = Job(code="JOB-0900", title="Senior Python Developer", status="open", hiring_manager_id=manager_user.id, description="x")
    cand = Candidate(full_name="Kavya Nair", email="Kavya.Nair@example.com", phone="9876543210", total_experience=8)
    db.add_all([job, cand])
    db.flush()
    app = Application(job_id=job.id, candidate_id=cand.id, stage="offer")
    db.add(app)
    db.flush()
    db.add(Offer(application_id=app.id, designation="Lead Engineer", annual_ctc=3_200_000, joining_date=date(2026, 12, 15),
                 body="x", status="accepted"))
    db.commit()
    res = client.post(f"{R}/applications/{app.id}/move", headers=hr, json={"stage": "joined"})
    assert res.status_code == 200, res.text
    onb = db.scalar(select(Onboarding).where(Onboarding.application_id == app.id))
    assert onb is not None and onb.full_name == "Kavya Nair" and onb.email == "kavya.nair@example.com"
    assert onb.designation == "Lead Engineer" and onb.joining_date == date(2026, 12, 15) and onb.annual_ctc == "3200000"
    assert onb.manager_id == team["manager_emp"].id and onb.requires_experience_letter is True
    assert {t.category for t in onb.tasks} == {"technical", "it"}
    detail = client.get(f"{O}/{onb.id}", headers=hr).json()
    assert detail["percent"] < 20 and detail["current_step"] == "documents" and detail["annual_ctc"] == "••••••"
    assert [d["doc_type"] for d in detail["required_documents"]] == ["aadhaar", "pan", "education_certificate", "experience_letter"]
    # Idempotent: the hook never creates a second record
    from app.services.onboarding import workflow

    assert workflow.create_from_application(db, db.get(Application, app.id), hr_user).id == onb.id


# ---- Documents ---------------------------------------------------------------------------
def test_document_upload_matches_and_flags_mismatches(client, team):
    _, hr = team["hr"]
    onb = new_joiner(client, hr)
    good = upload(client, hr, onb["id"], "aadhaar", aadhaar_pdf())
    assert checks(good) == {"name": "pass", "dob": "pass", "aadhaar": "pass"} and good["suggestion"] == "match"
    assert AADHAAR not in (good["text_preview"] or "")  # masked on screen
    bad = upload(client, hr, onb["id"], "pan", pan_pdf(name="RAHUL VERMA", pan="ZZZPZ9999Z", dob="01/01/1990"))
    assert checks(bad) == {"name": "fail", "dob": "fail", "pan": "fail"} and bad["suggestion"] == "mismatch"
    tracker = client.get(O, headers=hr).json()["items"][0]
    assert tracker["flagged_documents"] == 1 and tracker["documents_to_review"] == 2 and tracker["missing_documents"] == 1
    # HR rejects with a reason, the joiner re-uploads, HR verifies
    assert client.post(f"{O}/documents/{bad['id']}/review", headers=hr, json={"decision": "rejected"}).status_code == 400
    detail = client.post(f"{O}/documents/{bad['id']}/review", headers=hr, json={"decision": "rejected", "note": "Someone else's PAN"}).json()
    assert {d["doc_type"]: d["status"] for d in detail["required_documents"]}["pan"] == "rejected"
    # Correcting the entered DOB re-runs the checks
    detail = client.patch(f"{O}/{onb['id']}", headers=hr, json={"date_of_birth": "1994-03-15"}).json()
    aad = next(d for d in detail["documents"] if d["doc_type"] == "aadhaar")
    assert checks(aad)["dob"] == "fail"


def test_unsupported_and_image_uploads(client, team):
    _, hr = team["hr"]
    onb = new_joiner(client, hr)
    res = client.post(f"{O}/{onb['id']}/documents", headers=hr, files={"file": ("x.exe", b"MZ...")}, data={"doc_type": "aadhaar"})
    assert res.status_code == 400
    img = upload(client, hr, onb["id"], "aadhaar", PNG, "aadhaar.png")
    assert img["extraction_method"] in ("none", "ocr")
    if img["extraction_method"] == "none":  # this machine has no Tesseract
        assert img["checks"][0]["status"] == "manual" and "OCR not available" in img["checks"][0]["detail"]


def test_invalid_ids_are_rejected_on_entry(client, team):
    _, hr = team["hr"]
    bad = {"full_name": "A B", "designation": "X", "joining_date": "2026-12-01"}
    assert client.post(O, headers=hr, json={**bad, "aadhaar_number": AADHAAR[:-1] + "0" if AADHAAR[-1] != "0" else AADHAAR[:-1] + "1"}).status_code == 422
    assert client.post(O, headers=hr, json={**bad, "pan_number": "ABCCN1234K"}).status_code == 422


# ---- Employee record + login ----------------------------------------------------------------
def _verify_all(client, hr, onb_id):
    for doc_type, data in (("aadhaar", aadhaar_pdf()), ("pan", pan_pdf()), ("education_certificate", letter_pdf())):
        doc = upload(client, hr, onb_id, doc_type, data)
        client.post(f"{O}/documents/{doc['id']}/review", headers=hr, json={"decision": "verified"})


def test_employee_record_created_from_joiner(client, db, team):
    _, hr = team["hr"]
    onb = new_joiner(client, hr)
    defaults = client.get(f"{O}/{onb['id']}/employee-record", headers=hr).json()
    assert defaults["first_name"] == "Kavya" and defaults["last_name"] == "Nair"
    assert defaults["employee_code"] == f"EMP-{date.today().year}-0001"
    body = {k: defaults[k] for k in ("first_name", "last_name", "email", "phone", "date_of_birth", "gender", "joining_date")}
    blocked = client.post(f"{O}/{onb['id']}/employee-record", headers=hr, json=body)
    assert blocked.status_code == 400 and "Verify these documents first" in blocked.json()["detail"]
    _verify_all(client, hr, onb["id"])
    res = client.post(f"{O}/{onb['id']}/employee-record", headers=hr, json={**body, "create_login": True})
    assert res.status_code == 201, res.text
    out = res.json()
    assert out["employee_code"] == f"EMP-{date.today().year}-0001" and out["documents_copied"] == 3
    assert out["login_email"] == "kavya.nair@example.com" and out["temporary_password"]  # SMTP is off in tests: shown once
    db.expire_all()
    emp = db.get(Employee, out["employee_id"])
    assert emp.aadhaar_number == AADHAAR and emp.pan_number == PAN and emp.salary_structure["ctc_annual"] == 3000000
    raw = db.execute(text("SELECT aadhaar_number, pan_number FROM employees WHERE id = :i"), {"i": emp.id}).one()
    assert AADHAAR not in raw[0] and PAN not in raw[1]  # encrypted at rest
    log = db.scalar(select(AuditLog).where(AuditLog.entity_type == "employees", AuditLog.entity_id == str(emp.id), AuditLog.action == "create"))
    assert log is not None and log.new_values["aadhaar_number"] != AADHAAR  # audit masks sensitive values
    assert db.scalar(select(EmployeeDocument).where(EmployeeDocument.employee_id == emp.id, EmployeeDocument.category == "id_proof"))
    user = db.scalar(select(User).where(User.email == "kavya.nair@example.com"))
    assert user.role == "employee" and user.employee_id == emp.id
    assert client.post("/api/v1/auth/login", json={"email": user.email, "password": out["temporary_password"]}).status_code == 200
    # Twice is refused; the employee API sees the record, masked
    assert client.post(f"{O}/{onb['id']}/employee-record", headers=hr, json=body).status_code == 409
    assert client.get(f"/api/v1/employees/{emp.id}", headers=hr).json()["aadhaar_number"] == f"XXXX XXXX {AADHAAR[-4:]}"


def test_explicit_employee_code_must_be_unique(client, db, team):
    _, hr = team["hr"]
    make_employee(db, employee_code="EMP-TAKEN")
    onb = new_joiner(client, hr)
    _verify_all(client, hr, onb["id"])
    body = {"employee_code": "EMP-TAKEN", "first_name": "Kavya", "last_name": "Nair", "email": "kavya@corp.example.com",
            "joining_date": date.today().isoformat()}
    assert client.post(f"{O}/{onb['id']}/employee-record", headers=hr, json=body).status_code == 409


# ---- Full flow to completion ------------------------------------------------------------------
def test_onboarding_completes_only_when_every_step_is_done(client, db, team):
    _, hr = team["hr"]
    manager_user, mgr = team["manager"]
    onb = new_joiner(client, hr)
    oid = onb["id"]
    assert client.post(f"{O}/{oid}/complete", headers=hr).status_code == 400
    _verify_all(client, hr, oid)
    # Technical validation by the assigned lead (a manager with view-only access)
    client.patch(f"{O}/{oid}/technical", headers=hr, json={"technical_lead_id": manager_user.id})
    detail = client.get(f"{O}/{oid}", headers=mgr).json()
    assert detail["can_edit_technical"]
    assert client.patch(f"{O}/{oid}/technical", headers=mgr, json={"tech_result": "passed"}).status_code == 400  # checklist open
    for t in [t for t in detail["tasks"] if t["category"] == "technical"]:
        assert client.patch(f"{O}/tasks/{t['id']}", headers=mgr, json={"status": "done"}).status_code == 200
    assert client.patch(f"{O}/{oid}/technical", headers=mgr, json={"tech_result": "passed", "tech_remarks": "Strong."}).status_code == 200
    it_task = next(t for t in detail["tasks"] if t["category"] == "it")
    assert client.patch(f"{O}/tasks/{it_task['id']}", headers=mgr, json={"status": "done"}).status_code == 403  # IT is HR's
    for t in [t for t in detail["tasks"] if t["category"] == "it"]:
        client.patch(f"{O}/tasks/{t['id']}", headers=hr, json={"status": "done", "notes": "OK"})
    # Employee record, project tagging
    body = {"first_name": "Kavya", "last_name": "Nair", "email": "kavya.nair@corp.example.com", "joining_date": date.today().isoformat()}
    assert client.post(f"{O}/{oid}/employee-record", headers=hr, json=body).status_code == 201
    project = client.get("/api/v1/lookups", headers=hr).json()["projects"][0]["id"]
    detail = client.patch(f"{O}/{oid}/assignment", headers=hr, json={"project_id": project, "site_id": None,
                                                                    "manager_id": team["manager_emp"].id}).json()
    assert db.get(Employee, detail["employee"]["id"]).project_id == project
    # Induction: scheduled, attended
    start = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    s = client.post(f"{O}/induction/sessions", headers=hr, json={"title": "Welcome & policies", "starts_at": start,
                                                                 "onboarding_ids": [oid]}).json()
    assert [a["full_name"] for a in s["attendees"]] == ["Kavya Nair"]
    still_open = client.post(f"{O}/{oid}/complete", headers=hr)
    assert still_open.status_code == 400 and "Induction" in still_open.json()["detail"]
    client.post(f"{O}/induction/sessions/{s['id']}/attendance", headers=hr, json={"onboarding_id": oid, "attended": True})
    done = client.post(f"{O}/{oid}/complete", headers=hr).json()
    assert done["status"] == "completed" and done["percent"] == 100 and all(s["done"] for s in done["steps"])


def test_api_datetimes_carry_their_time_zone(client, team):
    """SQLite stores datetimes without an offset; the API must still send UTC with a zone,
    or browsers show times shifted by the viewer's UTC offset."""
    _, hr = team["hr"]
    start = datetime(2026, 12, 4, 11, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    client.post(f"{O}/induction/sessions", headers=hr, json={"title": "Welcome", "starts_at": start.isoformat()})
    listed = client.get(f"{O}/induction/sessions", headers=hr).json()[0]["starts_at"]
    assert datetime.fromisoformat(listed.replace("Z", "+00:00")) == start  # same instant, zone included


def test_future_induction_attendance_and_cancel_rules(client, team):
    _, hr = team["hr"]
    onb = new_joiner(client, hr)
    start = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    s = client.post(f"{O}/induction/sessions", headers=hr, json={"title": "IT security", "starts_at": start,
                                                                 "onboarding_ids": [onb["id"]]}).json()
    res = client.post(f"{O}/induction/sessions/{s['id']}/attendance", headers=hr, json={"onboarding_id": onb["id"], "attended": True})
    assert res.status_code == 400
    assert client.post(f"{O}/{onb['id']}/cancel", headers=hr).json()["status"] == "cancelled"
    assert client.post(f"{O}/{onb['id']}/documents", headers=hr, files={"file": ("a.pdf", aadhaar_pdf())},
                       data={"doc_type": "aadhaar"}).status_code == 400


def test_welcome_email_uses_template_when_ai_is_off(client, team):
    _, hr = team["hr"]
    onb = new_joiner(client, hr)
    d = client.post(f"{O}/{onb['id']}/welcome/draft", headers=hr).json()
    assert d["source"] == "template" and "Dear Kavya" in d["body"] and d["to"] == "kavya.nair@example.com"
    sent = client.post(f"{O}/{onb['id']}/welcome/send", headers=hr, json={"subject": d["subject"], "body": d["body"]}).json()
    assert sent["welcome_sent_at"]


def test_ai_welcome_prompt_has_no_personal_data(monkeypatch):
    from app.services.onboarding import texts

    seen = {}

    def fake(prompt, system, max_tokens=700):
        seen["prompt"] = prompt
        return "Subject: Welcome {first_name}\n\nHi {first_name}, see you soon. {sender_name}"

    monkeypatch.setattr(texts, "_try_llm", fake)
    subject, body, source = texts.draft_welcome({"first_name": "Kavya", "designation": "Analyst", "joining_date": "1 Dec",
                                                  "manager_name": "Vikram Mehta", "sender_name": "Sunita"})
    assert source == "ai" and subject == "Welcome Kavya" and "Hi Kavya" in body
    assert "Kavya" not in seen["prompt"] and "Vikram" not in seen["prompt"]


# ---- Masking & permissions ------------------------------------------------------------------
def test_ids_are_masked_and_reveal_is_audited(client, db, team):
    _, hr = team["hr"]
    _, mgr = team["manager"]
    onb = new_joiner(client, hr)
    masked = client.get(f"{O}/{onb['id']}", headers=hr).json()
    assert masked["aadhaar_number"] == f"XXXX XXXX {AADHAAR[-4:]}" and masked["pan_number"] == "ABXXXXXXXK" and masked["sensitive_masked"]
    assert client.get(f"{O}/{onb['id']}", headers=mgr, params={"reveal": True}).status_code == 403
    full = client.get(f"{O}/{onb['id']}", headers=hr, params={"reveal": True}).json()
    assert full["aadhaar_number"] == AADHAAR and full["annual_ctc"] == "3000000"
    assert db.scalar(select(AuditLog).where(AuditLog.action == "view_sensitive", AuditLog.entity_type == "onb_joiners"))
    raw = db.execute(text("SELECT aadhaar_number FROM onb_joiners WHERE id = :i"), {"i": onb["id"]}).scalar()
    assert AADHAAR not in raw


def test_manager_is_read_only_unless_technical_lead(client, team):
    _, hr = team["hr"]
    _, mgr = team["manager"]
    _, other = team["other_manager"]
    onb = new_joiner(client, hr, manager_id=team["manager_emp"].id)
    assert client.get(O, headers=mgr).status_code == 200
    assert client.post(f"{O}/{onb['id']}/documents", headers=mgr, files={"file": ("a.pdf", aadhaar_pdf())},
                       data={"doc_type": "aadhaar"}).status_code == 403
    assert client.get(f"{O}/{onb['id']}", headers=other).status_code == 404  # not their joiner: not even visible
    assert client.patch(f"{O}/{onb['id']}/technical", headers=other, json={"tech_remarks": "x"}).status_code == 404
    assert client.patch(f"{O}/{onb['id']}/technical", headers=mgr, json={"technical_lead_id": 1}).status_code == 403


def _onboarding_routes(client):
    for path, ops in client.app.openapi()["paths"].items():
        if path.startswith(O):
            for method in sorted(ops):
                yield method.upper(), path, re.sub(r"\{[^}]+\}", "1", path)


def test_every_onboarding_route_checks_the_onboarding_permission(client, team):
    _, emp = team["employee"]
    _, hr = team["hr"]
    routes = list(_onboarding_routes(client))
    assert len(routes) >= 30
    for method, path, url in routes:
        res = client.request(method, url, headers=emp, json={})
        assert res.status_code == 403, f"{method} {path} -> {res.status_code} for an employee"
    for method, path, url in routes:
        if method == "DELETE":
            continue
        res = client.request(method, url, headers=hr, json={})
        assert res.status_code != 403, f"{method} {path} refused for HR: {res.text}"
