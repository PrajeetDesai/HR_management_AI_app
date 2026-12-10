"""
The HR workload study ("HR Work Load"): 71 HR tasks in 8 areas, one test each.

Every test carries the task number from the study (test_1_04 is task 1.4) and checks that the app really does the task,
on the full demo data that `python run.py` creates, signed in as the demo users:

- AI tasks: the app does the work (reads, checks, calculates, scores, forecasts or drafts) and a person decides.
- Manual tasks: people do the work, and the app keeps the records, checklists, approvals and reminders.
"""
from __future__ import annotations

import io
import json
import re
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.models import (
    Application, AttendanceDay, BillableStatus, Candidate, Claim, Department, Designation, Employee, ExitCase, GrievanceExample, Job,
    Notification, OvertimeEntry, PayProfile, PayrollRun, Project, Site, SkillDictionary, User,
)
from app.services import notifications
from app.services.onboarding import verification
from tests.conftest import login, make_employee

API = "/api/v1"
REC, ONB, ATT, LEAVE, CLAIMS, PAY, COMP = (f"{API}/{p}" for p in ("recruitment", "onboarding", "attendance", "leave", "claims", "payroll", "compliance"))
WF, AN, REL, EXIT, STRAT = (f"{API}/{p}" for p in ("workforce", "analytics", "relations", "exit", "strategic"))
DEMO_PASSWORD = "Demo@12345!"


# ---- Helpers ---------------------------------------------------------------------------------------------------
@pytest.fixture
def demo(sample, client):
    """Sign-in headers of the four demo users, on a fresh copy of the demo data."""
    return {who: login(client, f"{who}@example.com", DEMO_PASSWORD) for who in ("admin", "hr", "manager", "employee")}


@pytest.fixture
def outbox(monkeypatch):
    """Emails the app sends, captured instead of sent."""
    sent: list[notifications.Email] = []

    class Immediate:
        def submit(self, fn, email):
            sent.append(email)

    monkeypatch.setattr(notifications, "_email_pool", Immediate())
    return sent


def items(body):
    return body["items"] if isinstance(body, dict) and "items" in body else body


def user(db, email: str) -> User:
    return db.scalar(select(User).where(User.email == email))


def employee(db, email: str) -> Employee:
    return db.scalar(select(Employee).where(Employee.email == email))


def job(db, code: str) -> Job:
    return db.scalar(select(Job).where(Job.code == code))


def apps_in(db, code: str, stage: str) -> list[Application]:
    return list(db.scalars(select(Application).where(Application.job_id == job(db, code).id, Application.stage == stage).order_by(Application.id)))


def lookup(db, model, code: str):
    return db.scalar(select(model).where(model.code == code))


def approve_all(client, demo, request_id: int, order=("manager", "hr", "admin")) -> dict:
    """Approve every step of an approval request, each step by the demo user it waits for."""
    for _ in range(8):
        req = client.get(f"{API}/approvals/{request_id}", headers=demo["admin"]).json()
        if req["status"] != "pending":
            return req
        for who in order:
            if client.post(f"{API}/approvals/{request_id}/approve", headers=demo[who], json={"comment": "OK"}).status_code == 200:
                break
        else:
            raise AssertionError(f"No demo user could approve request {request_id}: {req}")
    raise AssertionError(f"Request {request_id} is still pending")


def pdf(lines: list[str]) -> bytes:
    from fpdf import FPDF

    doc = FPDF()
    doc.add_page()
    doc.set_font("Helvetica", size=11)
    for line in lines:
        doc.multi_cell(0, 6, line or " ", new_x="LMARGIN", new_y="NEXT")
    return bytes(doc.output())


def docx(lines: list[str]) -> bytes:
    import docx as python_docx

    d = python_docx.Document()
    for line in lines:
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


DEMO_HOLIDAYS = {(1, 26), (3, 14), (5, 1), (8, 15), (10, 2), (10, 20), (10, 21), (12, 25)}


def is_holiday(d: date) -> bool:
    return (d.month, d.day) in DEMO_HOLIDAYS


def last_workday(before: date | None = None) -> date:
    d = (before or date.today()) - timedelta(days=1)
    while d.weekday() == 6 or is_holiday(d):
        d -= timedelta(days=1)
    return d


def last_month() -> tuple[date, date]:
    end = date.today().replace(day=1) - timedelta(days=1)
    return end.replace(day=1), end


def future_monday(weeks: int = 3) -> date:
    d = date.today() + timedelta(days=7 * weeks)
    if d.month == 12 or (d.month == 11 and d.day > 20):  # keep clear of the year end
        d = date(d.year + (d.month == 12), 2, 2)
    return d - timedelta(days=d.weekday())


def draft_run(db) -> PayrollRun:
    return db.scalar(select(PayrollRun).where(PayrollRun.status == "draft"))


def train(client, demo, kind: str = "all") -> None:
    res = client.post(f"{AN}/models/train", headers=demo["hr"], json={"kind": kind})
    assert res.status_code == 200, res.text
    assert all(r["ok"] for r in res.json()["results"]), res.json()


# ======================================================================================================================
# 1. Recruitment and Talent Acquisition
# ======================================================================================================================
def test_1_01_job_description_preparation(client, demo):
    """1.1 Job description preparation (AI, 70%): the app drafts it; HR edits it."""
    res = client.post(f"{REC}/jd/generate", headers=demo["hr"], json={"title": "HR Generalist", "location": "Bengaluru", "experience_min": 3,
                                                                     "skills": ["Recruitment", "Employee Relations"]})
    assert res.status_code == 200, res.text
    jd = res.json()
    assert jd["source"] == "template" and "HR Generalist" in jd["text"] and "Employee Relations" in jd["text"]
    made = client.post(f"{REC}/jobs", headers=demo["hr"], json={"title": "HR Generalist", "location": "Bengaluru", "description": jd["text"]})
    assert made.status_code == 201, made.text
    edited = client.patch(f"{REC}/jobs/{made.json()['id']}", headers=demo["hr"], json={"description": jd["text"] + "\nEdited by HR."})
    assert edited.status_code == 200 and edited.json()["description"].endswith("Edited by HR.")


RESUME = ["Nisha Kulkarni", "Payroll Analyst at ADP India", "Location: Mumbai | nisha.kulkarni@example.com | +91 98200 45678",
          "Summary: Payroll analyst with 4 years of experience in payroll processing, PF & ESI, TDS and Excel.",
          "Education: B.Com, Mumbai University 2016 - 2019",
          "Notice period: 30 days", "Expected CTC: 7 LPA"]


def test_1_02_candidate_sourcing(client, demo, sample):
    """1.2 Candidate sourcing (AI, 90%): bulk resumes and job-portal files are read; duplicates are merged."""
    payroll_job = job(sample, "JOB-0002")
    files = [("files", ("nisha.pdf", io.BytesIO(pdf(RESUME)), "application/pdf")),
             ("files", ("nisha.docx", io.BytesIO(docx(RESUME)), "application/octet-stream"))]
    res = client.post(f"{REC}/candidates/upload-resumes", headers=demo["hr"], data={"job_id": str(payroll_job.id)}, files=files)
    assert res.status_code == 200, res.text
    out = res.json()
    assert (out["created"], out["merged"], out["added_to_job"]) == (1, 1, 1)  # the same person twice: one candidate
    cand = client.get(f"{REC}/candidates/{out['candidate_ids'][0]}", headers=demo["hr"]).json()
    assert cand["full_name"] == "Nisha Kulkarni" and cand["email"] == "nisha.kulkarni@example.com" and cand["location"] == "Mumbai"
    assert {"Payroll Processing", "Excel", "TDS"} <= set(cand["skills"]) and cand["total_experience"] == 4

    known = sample.scalar(select(Candidate).where(Candidate.full_name == "Pooja Shah"))
    before = sample.scalar(select(func.count()).select_from(Candidate))
    csv_data = ("Candidate Name,Email ID,Mobile No,Current Location,Total Experience,Key Skills\n"
                "Tanvi Joshi,tanvi.joshi@example.com,9876500011,Pune,2 years,\"Excel, Payroll Processing\"\n"
                f"Pooja Shah,{known.email},,Mumbai,3,Excel\n").encode()
    res = client.post(f"{REC}/candidates/import", headers=demo["hr"], data={"source_detail": "Naukri"},
                      files={"file": ("naukri.csv", io.BytesIO(csv_data), "text/csv")})
    assert res.status_code == 200, res.text
    assert (res.json()["created"], res.json()["merged"]) == (1, 1)
    assert sample.scalar(select(func.count()).select_from(Candidate)) == before + 1


def test_1_03_vendor_coordination(client, demo):
    """1.3 Vendor coordination (manual): register of recruitment vendors with contacts and notes."""
    vendors = {v["name"]: v for v in items(client.get(f"{REC}/vendors", headers=demo["hr"]).json())}
    assert {"TalentBridge Consultants", "PeopleFirst Staffing", "Campus Connect"} <= set(vendors)
    v = client.post(f"{REC}/vendors", headers=demo["hr"], json={"name": "HireWell Partners", "email": "hello@hirewell.example.com", "fee_percent": 8})
    assert v.status_code == 201, v.text
    vid = v.json()["id"]
    assert client.post(f"{REC}/vendors/{vid}/contacts", headers=demo["hr"], json={"name": "Meena Rao", "title": "Account Manager"}).status_code == 201
    assert client.post(f"{REC}/vendors/{vid}/notes", headers=demo["hr"], json={"body": "Agreed 8% fee, 60-day replacement."}).status_code == 201
    detail = client.get(f"{REC}/vendors/{vid}", headers=demo["hr"]).json()
    assert [c["name"] for c in detail["contacts"]] == ["Meena Rao"] and detail["note_log"][0]["body"].startswith("Agreed 8%")
    sourced = items(client.get(f"{REC}/vendors/{vendors['TalentBridge Consultants']['id']}/candidates", headers=demo["hr"]).json())
    assert {"Rohan Kulkarni", "Kavya Nair", "Deepa Pillai"} <= {c["candidate"]["full_name"] for c in sourced}


def test_1_04_resume_screening(client, demo, sample):
    """1.4 Resume screening (AI, 90%): scores 0-100 with reasons; people shortlist."""
    python_job = job(sample, "JOB-0001")
    stages = {a.id: a.stage for a in sample.scalars(select(Application).where(Application.job_id == python_job.id))}
    res = client.post(f"{REC}/jobs/{python_job.id}/screen", headers=demo["hr"])
    assert res.status_code == 200, res.text
    listed = items(client.get(f"{REC}/jobs/{python_job.id}/applications", headers=demo["hr"]).json())
    active = [a for a in listed if a["stage"] not in ("rejected", "joined")]
    assert active and all(a["score"] is not None and 0 <= a["score"] <= 100 for a in active)
    best = max(active, key=lambda a: a["score"])
    detail = client.get(f"{REC}/applications/{best['id']}", headers=demo["hr"]).json()
    assert detail["score_details"]["reasons"], detail
    sample.expire_all()
    assert {a.id: a.stage for a in sample.scalars(select(Application).where(Application.job_id == python_job.id))} == stages  # nobody moved
    applied = next(a for a in active if a["stage"] == "applied")
    moved = client.post(f"{REC}/applications/{applied['id']}/move", headers=demo["hr"], json={"stage": "screened"})
    assert moved.status_code == 200 and moved.json()["stage"] == "screened"


def test_1_05_interview_scheduling(client, demo, sample, outbox):
    """1.5 Interview scheduling (AI, 90%): clashes found, free slots suggested, invites sent with a calendar file."""
    app = apps_in(sample, "JOB-0001", "screened")[0]
    mgr = user(sample, "manager@example.com")
    slots = client.get(f"{REC}/interviews/suggest", headers=demo["hr"], params={"application_id": app.id, "panel": str(mgr.id)}).json()["slots"]
    assert slots
    start = datetime.fromisoformat(slots[0]["starts_at"])
    res = client.post(f"{REC}/interviews", headers=demo["hr"], json={
        "application_id": app.id, "round_name": "Technical 1", "starts_at": start.isoformat(), "duration_minutes": 60,
        "panel_user_ids": [mgr.id], "mode": "video", "location": "https://meet.example.com/abc"})
    assert res.status_code == 201, res.text
    invite = outbox[-1]
    assert invite.attachments and invite.attachments[0].filename.endswith(".ics") and b"BEGIN:VEVENT" in invite.attachments[0].data
    other = apps_in(sample, "JOB-0001", "applied")[0]
    check = client.post(f"{REC}/interviews/check", headers=demo["hr"], json={
        "application_id": other.id, "starts_at": (start + timedelta(minutes=30)).isoformat(), "duration_minutes": 60, "panel_user_ids": [mgr.id]})
    assert check.json()["clashes"], check.text
    ics = client.get(f"{REC}/interviews/{res.json()['id']}/ics", headers=demo["hr"])
    assert ics.status_code == 200 and "text/calendar" in ics.headers["content-type"] and "BEGIN:VCALENDAR" in ics.text
    sample.expire_all()
    assert sample.get(Application, app.id).stage == "interview"


def test_1_06_panel_coordination(client, demo, sample):
    """1.6 Panel coordination (manual): HR chooses the panel; the app checks the panel's interviews for clashes."""
    payroll_job = job(sample, "JOB-0002")
    mgr = user(sample, "manager@example.com")
    res = client.post(f"{REC}/jobs/{payroll_job.id}/panel", headers=demo["hr"], json={"user_id": mgr.id, "panel_role": "Hiring manager",
                                                                                    "availability_notes": "Tue and Thu afternoons"})
    assert res.status_code in (200, 201), res.text
    panel = items(client.get(f"{REC}/jobs/{payroll_job.id}/panel", headers=demo["hr"]).json())
    assert any(p["user"]["id"] == mgr.id and p["panel_role"] == "Hiring manager" for p in panel)
    first, second = apps_in(sample, "JOB-0002", "applied")[:2]
    slot = client.get(f"{REC}/interviews/suggest", headers=demo["hr"], params={"application_id": first.id, "panel": str(mgr.id)}).json()["slots"][0]
    body = {"starts_at": slot["starts_at"], "panel_user_ids": [mgr.id], "send_invite": False}
    assert client.post(f"{REC}/interviews", headers=demo["hr"], json={**body, "application_id": first.id}).status_code == 201
    clash = client.post(f"{REC}/interviews", headers=demo["hr"], json={**body, "application_id": second.id})
    assert clash.status_code == 409, clash.text


def _interview_with_manager(client, demo, sample) -> dict:
    app = apps_in(sample, "JOB-0001", "applied")[0]
    mgr = user(sample, "manager@example.com")
    slot = client.get(f"{REC}/interviews/suggest", headers=demo["hr"], params={"application_id": app.id, "panel": str(mgr.id)}).json()["slots"][0]
    res = client.post(f"{REC}/interviews", headers=demo["hr"], json={"application_id": app.id, "starts_at": slot["starts_at"],
                                                                     "panel_user_ids": [mgr.id], "send_invite": False})
    assert res.status_code == 201, res.text
    return res.json()


def test_1_07_candidate_feedback_collection(client, demo, sample):
    """1.7 Candidate feedback collection (manual): interviewers enter feedback and ratings."""
    iv = _interview_with_manager(client, demo, sample)
    body = {"ratings": {"technical": 4, "communication": 5, "problem_solving": 4, "culture_fit": 4}, "recommendation": "yes", "comments": "Strong on Django."}
    assert client.post(f"{REC}/interviews/{iv['id']}/feedback", headers=demo["employee"], json=body).status_code == 403  # not on the panel
    res = client.post(f"{REC}/interviews/{iv['id']}/feedback", headers=demo["manager"], json=body)
    assert res.status_code == 201 and res.json()["overall"] == 4.25, res.text
    listed = client.get(f"{REC}/interviews/{iv['id']}/feedback", headers=demo["hr"]).json()
    assert [f["comments"] for f in items(listed)] == ["Strong on Django."]


def test_1_08_candidate_benchmarking(client, demo, sample):
    """1.8 Candidate benchmarking (AI, 70%): 2-4 candidates side by side."""
    python_job = job(sample, "JOB-0001")
    picked = [a for a in items(client.get(f"{REC}/jobs/{python_job.id}/applications", headers=demo["hr"]).json()) if a["stage"] != "rejected"][:3]
    res = client.get(f"{REC}/jobs/{python_job.id}/benchmark", headers=demo["hr"], params={"ids": ",".join(str(a["id"]) for a in picked)})
    assert res.status_code == 200, res.text
    rows = res.json()["candidates"]
    assert len(rows) == 3 and all({"name", "skills_missing", "budget"} <= set(r) for r in rows)
    assert client.get(f"{REC}/jobs/{python_job.id}/benchmark", headers=demo["hr"], params={"ids": str(picked[0]["id"])}).status_code == 400


def test_1_09_approval_management(client, demo, sample):
    """1.9 Approval management (AI, 90%): requisitions (HR -> Admin) and offers (hiring manager -> Admin) follow approval chains."""
    made = client.post(f"{REC}/jobs", headers=demo["manager"], json={"title": "QA Engineer", "location": "Pune", "experience_min": 2,
                                                                     "skills_required": ["Python"], "description": "Test our HR platform."}).json()
    sub = client.post(f"{REC}/jobs/{made['id']}/submit", headers=demo["manager"]).json()
    assert sub["status"] == "pending_approval"
    rid = sub["approval_request_id"]
    assert rid in [r["id"] for r in items(client.get(f"{API}/approvals/inbox", headers=demo["hr"]).json())]
    assert client.post(f"{API}/approvals/{rid}/approve", headers=demo["hr"], json={}).status_code == 200
    assert client.get(f"{REC}/jobs/{made['id']}", headers=demo["hr"]).json()["status"] == "pending_approval"  # Admin's step left
    assert client.post(f"{API}/approvals/{rid}/approve", headers=demo["admin"], json={}).status_code == 200
    assert client.get(f"{REC}/jobs/{made['id']}", headers=demo["hr"]).json()["status"] == "open"

    app = apps_in(sample, "JOB-0001", "interview")[0]
    offer = client.post(f"{REC}/applications/{app.id}/offers", headers=demo["hr"], json={
        "designation": "Senior Python Developer", "annual_ctc": 2_300_000, "joining_date": (date.today() + timedelta(days=45)).isoformat(),
        "expires_on": (date.today() + timedelta(days=10)).isoformat()}).json()
    sub = client.post(f"{REC}/offers/{offer['id']}/submit", headers=demo["hr"]).json()
    assert sub["status"] == "pending_approval"
    steps = client.get(f"{API}/approvals/{sub['approval_request_id']}", headers=demo["hr"]).json()["steps"]
    assert steps[0]["approver_user_id"] == user(sample, "manager@example.com").id  # the job's hiring manager first
    assert approve_all(client, demo, sub["approval_request_id"])["status"] == "approved"
    assert client.get(f"{REC}/applications/{app.id}/offers", headers=demo["hr"]).json()[0]["status"] == "approved"


def test_1_10_offer_release(client, demo, sample, outbox):
    """1.10 Offer release (AI, 90%): fills the template, makes a PDF and emails it once approved."""
    app = apps_in(sample, "JOB-0001", "interview")[0]
    offer = client.post(f"{REC}/applications/{app.id}/offers", headers=demo["hr"], json={
        "designation": "Senior Python Developer", "annual_ctc": 2_300_000, "joining_date": (date.today() + timedelta(days=45)).isoformat(),
        "expires_on": (date.today() + timedelta(days=10)).isoformat()}).json()
    assert client.post(f"{REC}/offers/{offer['id']}/send", headers=demo["hr"], json={}).status_code == 400  # not approved yet
    sub = client.post(f"{REC}/offers/{offer['id']}/submit", headers=demo["hr"]).json()
    approve_all(client, demo, sub["approval_request_id"])
    sent = client.post(f"{REC}/offers/{offer['id']}/send", headers=demo["hr"], json={})
    assert sent.status_code == 200 and sent.json()["status"] == "sent", sent.text
    email = outbox[-1]
    assert email.to == app.candidate.email and email.attachments[0].data.startswith(b"%PDF")
    assert app.candidate.full_name.split()[0] in email.text  # the template is filled in


def test_1_11_follow_up_communication(client, demo, sample, outbox):
    """1.11 Follow-up communication (AI, 70%): drafts emails; nothing is sent until HR has checked it."""
    app = apps_in(sample, "JOB-0001", "applied")[0]
    sent_before = len(outbox)
    res = client.post(f"{REC}/applications/{app.id}/draft-email", headers=demo["hr"], json={"kind": "status_update"})
    assert res.status_code == 200, res.text
    draft = res.json()
    assert draft["source"] == "template" and "{" not in draft["body"] and app.candidate.full_name.split()[0] in draft["body"]
    assert len(outbox) == sent_before  # a draft is not sent
    res = client.post(f"{REC}/applications/{app.id}/send-email", headers=demo["hr"], json={
        "kind": "status_update", "subject": draft["subject"], "body": draft["body"] + "\nChecked by HR"})
    assert res.status_code == 201 and outbox[-1].to == app.candidate.email and "Checked by HR" in outbox[-1].text
    comms = client.get(f"{REC}/candidates/{app.candidate_id}/communications", headers=demo["hr"]).json()
    assert items(comms)[0]["kind"] == "status_update"


# ======================================================================================================================
# 2. Employee Onboarding
# ======================================================================================================================
def aadhaar_number(base: str = "34567890123") -> str:
    return base + verification.verhoeff_check_digit(base)


AADHAAR, PAN = aadhaar_number(), "BHMPB4321K"
JOINER = {"full_name": "Ishita Bansal", "email": "ishita.bansal@example.com", "phone": "9876543299", "date_of_birth": "1996-07-21",
          "gender": "female", "designation": "Software Engineer", "annual_ctc": 1_400_000, "aadhaar_number": AADHAAR, "pan_number": PAN,
          "requires_experience_letter": False}


def aadhaar_pdf(name="Ishita Bansal", dob="21/07/1996", number=AADHAAR) -> bytes:
    return pdf(["Government of India", name, f"DOB: {dob}", "Female", f"{number[:4]} {number[4:8]} {number[8:]}"])


def pan_pdf(name="ISHITA BANSAL", pan=PAN, dob="21/07/1996") -> bytes:
    return pdf(["INCOME TAX DEPARTMENT", name, "Permanent Account Number", pan, dob])


def joiner(client, demo, **overrides) -> dict:
    res = client.post(ONB, headers=demo["hr"], json={**JOINER, "joining_date": date.today().isoformat(), **overrides})
    assert res.status_code == 201, res.text
    return res.json()


def upload_doc(client, demo, onb_id: int, doc_type: str, data: bytes) -> dict:
    res = client.post(f"{ONB}/{onb_id}/documents", headers=demo["hr"], files={"file": (f"{doc_type}.pdf", data)}, data={"doc_type": doc_type})
    assert res.status_code == 201, res.text
    return res.json()


def verified_joiner(client, demo) -> dict:
    onb = joiner(client, demo)
    for doc_type, data in (("aadhaar", aadhaar_pdf()), ("pan", pan_pdf()),
                           ("education_certificate", pdf(["This is to certify that", "Ishita Bansal", "has been awarded the degree of B.Tech"]))):
        doc = upload_doc(client, demo, onb["id"], doc_type, data)
        assert client.post(f"{ONB}/documents/{doc['id']}/review", headers=demo["hr"], json={"decision": "verified"}).status_code == 200
    return onb


def joiner_with_record(client, demo) -> tuple[dict, dict]:
    onb = verified_joiner(client, demo)
    defaults = client.get(f"{ONB}/{onb['id']}/employee-record", headers=demo["hr"]).json()
    body = {k: defaults[k] for k in ("first_name", "last_name", "email", "phone", "date_of_birth", "gender", "joining_date")}
    res = client.post(f"{ONB}/{onb['id']}/employee-record", headers=demo["hr"], json={**body, "create_login": True})
    assert res.status_code == 201, res.text
    return onb, res.json()


def test_2_01_document_verification(client, demo):
    """2.1 Document verification (AI, 90%): reads ID documents and checks name, birth date, Aadhaar and PAN; HR decides."""
    onb = joiner(client, demo)
    good = upload_doc(client, demo, onb["id"], "aadhaar", aadhaar_pdf())
    assert {c["key"]: c["status"] for c in good["checks"]} == {"name": "pass", "dob": "pass", "aadhaar": "pass"} and good["suggestion"] == "match"
    bad = upload_doc(client, demo, onb["id"], "pan", pan_pdf(name="RAHUL VERMA", pan="ZZZPZ9999Z", dob="01/01/1990"))
    assert {c["key"]: c["status"] for c in bad["checks"]} == {"name": "fail", "dob": "fail", "pan": "fail"} and bad["suggestion"] == "mismatch"
    assert client.post(f"{ONB}/documents/{good['id']}/review", headers=demo["hr"], json={"decision": "verified"}).status_code == 200
    detail = client.post(f"{ONB}/documents/{bad['id']}/review", headers=demo["hr"], json={"decision": "rejected", "note": "Someone else's PAN"}).json()
    assert {d["doc_type"]: d["status"] for d in detail["required_documents"]}.items() >= {"aadhaar": "verified", "pan": "rejected"}.items()


def test_2_02_technical_validation(client, demo, sample):
    """2.2 Technical validation (manual): checklist done by the technical lead, with a result."""
    onb = joiner(client, demo)
    mgr = user(sample, "manager@example.com")
    assert client.patch(f"{ONB}/{onb['id']}/technical", headers=demo["hr"], json={"technical_lead_id": mgr.id}).status_code == 200
    detail = client.get(f"{ONB}/{onb['id']}", headers=demo["manager"]).json()
    tech = [t for t in detail["tasks"] if t["category"] == "technical"]
    assert detail["can_edit_technical"] and tech
    assert client.patch(f"{ONB}/{onb['id']}/technical", headers=demo["manager"], json={"tech_result": "passed"}).status_code == 400  # checklist open
    for t in tech:
        assert client.patch(f"{ONB}/tasks/{t['id']}", headers=demo["manager"], json={"status": "done"}).status_code == 200
    res = client.patch(f"{ONB}/{onb['id']}/technical", headers=demo["manager"], json={"tech_result": "passed", "tech_remarks": "Good Python skills."})
    assert res.status_code == 200 and res.json()["tech_result"] == "passed", res.text


def test_2_03_employee_code_creation(client, demo):
    """2.3 Employee code creation (AI, 90%): next code in the format set in Settings."""
    code = client.get(f"{ONB}/employee-code/next", headers=demo["hr"]).json()["employee_code"]
    assert re.fullmatch(rf"EMP-{date.today().year}-\d{{4}}", code), code
    body = {"prefix": "GH", "separator": "-", "year": "YY", "digits": 4}
    assert client.put(f"{API}/settings/employee-code", headers=demo["admin"], json=body).status_code == 200
    assert client.get(f"{ONB}/employee-code/next", headers=demo["hr"]).json()["employee_code"] == f"GH-{date.today().year % 100:02d}-0001"


def test_2_04_hrms_entry(client, demo, sample):
    """2.4 Human Resource Management System entry (AI, 90%): employee record and login from the joiner's details."""
    onb, out = joiner_with_record(client, demo)
    emp = sample.get(Employee, out["employee_id"])
    assert emp.full_name == "Ishita Bansal" and emp.aadhaar_number == AADHAAR and emp.pan_number == PAN and emp.salary_structure["ctc_annual"] == 1_400_000
    assert out["employee_code"] and out["login_email"] == "ishita.bansal@example.com" and out["temporary_password"]
    assert client.post(f"{API}/auth/login", json={"email": out["login_email"], "password": out["temporary_password"]}).status_code == 200
    again = client.post(f"{ONB}/{onb['id']}/employee-record", headers=demo["hr"], json={
        "first_name": "Ishita", "last_name": "Bansal", "email": "ishita.bansal@example.com", "joining_date": date.today().isoformat()})
    assert again.status_code == 409, again.text  # one record per joiner


def test_2_05_information_technology_coordination(client, demo):
    """2.5 Information Technology coordination (manual): IT checklist for each joiner, with status."""
    onb = joiner(client, demo)
    it = [t for t in client.get(f"{ONB}/{onb['id']}", headers=demo["hr"]).json()["tasks"] if t["category"] == "it"]
    assert it
    extra = client.post(f"{ONB}/{onb['id']}/tasks", headers=demo["hr"], json={"category": "it", "title": "VPN access"})
    assert extra.status_code in (200, 201), extra.text
    for t in [t for t in client.get(f"{ONB}/{onb['id']}", headers=demo["hr"]).json()["tasks"] if t["category"] == "it"]:
        assert client.patch(f"{ONB}/tasks/{t['id']}", headers=demo["hr"], json={"status": "done", "notes": "Issued"}).status_code == 200
    detail = client.get(f"{ONB}/{onb['id']}", headers=demo["hr"]).json()
    assert all(t["status"] == "done" for t in detail["tasks"] if t["category"] == "it") and len([t for t in detail["tasks"] if t["category"] == "it"]) == len(it) + 1


def test_2_06_project_tagging(client, demo, sample):
    """2.6 Project tagging (manual): tags each joiner to a project."""
    onb, out = joiner_with_record(client, demo)
    project = lookup(sample, Project, "PHX")
    res = client.patch(f"{ONB}/{onb['id']}/assignment", headers=demo["hr"], json={"project_id": project.id, "site_id": None,
                                                                                 "manager_id": employee(sample, "manager@example.com").id})
    assert res.status_code == 200, res.text
    sample.expire_all()
    assert sample.get(Employee, out["employee_id"]).project_id == project.id


def test_2_07_employee_induction(client, demo, outbox):
    """2.7 Employee induction (manual): sessions, invitations with a calendar file, and attendance."""
    onb = joiner(client, demo)
    later = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    s = client.post(f"{ONB}/induction/sessions", headers=demo["hr"], json={"title": "Welcome and HR policies", "starts_at": later, "onboarding_ids": [onb["id"]]})
    assert s.status_code == 201, s.text
    assert [a["full_name"] for a in s.json()["attendees"]] == ["Ishita Bansal"]
    invite = next((e for e in outbox if e.to == "ishita.bansal@example.com"), None)
    assert invite is not None and any(a.filename.endswith(".ics") for a in invite.attachments), "no calendar invitation sent"
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    done = client.post(f"{ONB}/induction/sessions", headers=demo["hr"], json={"title": "IT security", "starts_at": past, "onboarding_ids": [onb["id"]]}).json()
    res = client.post(f"{ONB}/induction/sessions/{done['id']}/attendance", headers=demo["hr"], json={"onboarding_id": onb["id"], "attended": True})
    assert res.status_code == 200 and res.json()["attendees"][0]["attended"] is True, res.text


# ======================================================================================================================
# 3. Attendance and Payroll Operations
# ======================================================================================================================
def test_3_01_attendance_monitoring(client, demo, sample):
    """3.1 Attendance monitoring (AI, 90%): daily attendance from punches; late, absent and missing punches; unusual patterns."""
    day = last_workday()
    rows = items(client.get(f"{ATT}/daily", headers=demo["hr"], params={"day": day.isoformat()}).json())
    assert rows and {"present"} <= {r["status"] for r in rows}
    start, end = last_month()
    flags = set()
    for d in sample.scalars(select(AttendanceDay).where(AttendanceDay.day >= start, AttendanceDay.day <= end)):
        flags.update(d.flags or [])
    assert {"late", "absent", "missing_punch"} <= flags
    found = client.get(f"{ATT}/anomalies", headers=demo["hr"], params={"month": start.strftime("%Y-%m")}).json()
    assert found["analysed"] >= 10 and found["items"] and found["items"][0]["reasons"], found
    # Processing again from the punches gives the same attendance (nothing is lost).
    present = lambda: sample.scalar(select(func.count()).select_from(AttendanceDay).where(  # noqa: E731
        AttendanceDay.day >= start, AttendanceDay.day <= end, AttendanceDay.status == "present"))
    before = present()
    res = client.post(f"{ATT}/process", headers=demo["hr"], json={"start": start.isoformat(), "end": end.isoformat()})
    assert res.status_code == 200, res.text
    sample.expire_all()
    assert present() == before


def test_3_02_biometric_management(client, demo, sample):
    """3.2 Biometric management (AI, 90%): imports punch files from devices; ZKTeco pull when a device is set up."""
    new = []
    for first_name, bio in (("Kiran", "9101"), ("Manoj", "9102")):  # two new joiners whose punches are not in the app yet
        e = make_employee(sample, first_name=first_name, last_name="Desai", joining_date=date.today() - timedelta(days=30))
        sample.add(PayProfile(employee_id=e.id, biometric_id=bio))
        new.append(e)
    sample.commit()
    kiran, manoj = new
    day = last_workday()
    csv_text = (f"UserID,Punch Time\n9101,{day:%d/%m/%Y} 09:31\n9101,{day:%d/%m/%Y} 18:35\n9101,{day:%d/%m/%Y} 18:35\n"
                f"9102,{day:%d/%m/%Y} 10:05\n99999,{day:%d/%m/%Y} 09:00\n")
    prev = client.post(f"{ATT}/import/preview", headers=demo["hr"], files={"file": ("punches.csv", csv_text.encode())})
    assert prev.status_code == 200, prev.text
    mapping = prev.json()["suggested"]
    assert mapping["id_type"] == "biometric_id" and mapping["datetime_column"] == "Punch Time"
    out = client.post(f"{ATT}/import", headers=demo["hr"], files={"file": ("punches.csv", csv_text.encode())}, data={"mapping": json.dumps(mapping)}).json()
    assert (out["created"], out["duplicates"], out["unknown_ids"]) == (3, 1, ["99999"]), out
    sample.expire_all()
    k = sample.scalar(select(AttendanceDay).where(AttendanceDay.employee_id == kiran.id, AttendanceDay.day == day))
    m = sample.scalar(select(AttendanceDay).where(AttendanceDay.employee_id == manoj.id, AttendanceDay.day == day))
    assert k.status == "present" and k.worked_minutes == 544 and k.flags == []
    assert "missing_punch" in m.flags and "late" in m.flags  # one punch, at 10:05
    assert client.get(f"{ATT}/device", headers=demo["hr"]).json()["configured"] is False
    pull = client.post(f"{ATT}/device/pull", headers=demo["hr"])
    assert pull.status_code == 400 and "ZK_DEVICE_IP" in pull.json()["detail"]


def test_3_03_leave_management(client, demo, sample):
    """3.3 Leave management (AI, 90%): leave types, accrual, balances and holidays; requests go through approval."""
    codes = {t["code"] for t in client.get(f"{LEAVE}/types", headers=demo["employee"]).json()}
    assert {"CL", "EL", "SL", "LOP"} <= codes
    made = client.post(f"{LEAVE}/types", headers=demo["hr"], json={"code": "PL", "name": "Paternity leave", "annual_quota": 5})
    assert made.status_code == 201, made.text
    holiday = client.post(f"{LEAVE}/holidays", headers=demo["hr"], json={"day": future_monday(5).isoformat(), "name": "Company foundation day"})
    assert holiday.status_code == 201, holiday.text
    start = future_monday()
    cl = next(t for t in client.get(f"{LEAVE}/types", headers=demo["employee"]).json() if t["code"] == "CL")
    balance = lambda: {b["leave_type"]["code"]: b for b in client.get(f"{LEAVE}/balances", headers=demo["employee"],  # noqa: E731
                                                                      params={"year": start.year}).json()["balances"]}["CL"]
    before = balance()
    res = client.post(f"{LEAVE}/requests", headers=demo["employee"], json={"leave_type_id": cl["id"], "start_date": start.isoformat(),
                                                                          "end_date": (start + timedelta(days=1)).isoformat(), "reason": "Family function"})
    assert res.status_code == 201, res.text
    req = res.json()
    assert req["status"] == "pending" and req["days"] == 2
    assert client.post(f"{API}/approvals/{req['approval_request_id']}/approve", headers=demo["manager"], json={}).status_code == 200
    after = balance()
    assert after["used"] == before["used"] + 2 and after["available"] == before["available"] - 2
    el = next(b for b in client.get(f"{LEAVE}/balances", headers=demo["employee"]).json()["balances"] if b["leave_type"]["code"] == "EL")
    assert el["accrued"] > 0  # earned leave builds up month by month


def test_3_04_roster_handling(client, demo, sample):
    """3.4 Roster handling (manual): shifts, including night shifts that end the next morning, and shift assignments."""
    guard = make_employee(sample, first_name="Suresh", last_name="Yadav", joining_date=date.today() - timedelta(days=60),
                          site_id=lookup(sample, Site, "AMD").id)
    sample.add(PayProfile(employee_id=guard.id, biometric_id="9001"))
    sample.commit()
    night = client.post(f"{ATT}/shifts", headers=demo["hr"], json={"name": "Night", "code": "NIGHT", "start_time": "22:00", "end_time": "06:00",
                                                                   "grace_minutes": 10, "weekly_offs": [6]})
    assert night.status_code == 201, night.text
    first = date.today() - timedelta(days=3)  # two working nights in a row, both over
    while first.weekday() > 3 or is_holiday(first) or is_holiday(first + timedelta(days=1)):
        first -= timedelta(days=1)
    second, third = first + timedelta(days=1), first + timedelta(days=2)
    res = client.post(f"{ATT}/shifts/assign", headers=demo["hr"], json={"shift_id": night.json()["id"], "employee_ids": [guard.id],
                                                                       "start_date": (first - timedelta(days=7)).isoformat()})
    assert res.status_code == 200, res.text
    roster = items(client.get(f"{ATT}/roster", headers=demo["hr"], params={"on": first.isoformat(), "search": "Suresh"}).json())
    assert [r["shift"]["code"] for r in roster if r["employee"]["id"] == guard.id] == ["NIGHT"]
    # In at 22:05 and out at 06:02 the next morning is one full shift, not two broken days; the next night starts late.
    csv_text = (f"UserID,Punch Time\n9001,{first:%d/%m/%Y} 22:05\n9001,{second:%d/%m/%Y} 06:02\n"
                f"9001,{second:%d/%m/%Y} 22:25\n9001,{third:%d/%m/%Y} 06:10\n")
    mapping = {"id_column": "UserID", "id_type": "biometric_id", "datetime_column": "Punch Time"}
    out = client.post(f"{ATT}/import", headers=demo["hr"], files={"file": ("night.csv", csv_text.encode())}, data={"mapping": json.dumps(mapping)})
    assert out.status_code == 200 and out.json()["created"] == 4, out.text

    def nights():
        sample.expire_all()
        rows = {a.day: a for a in sample.scalars(select(AttendanceDay).where(AttendanceDay.employee_id == guard.id, AttendanceDay.day.in_((first, second))))}
        return [(a.status, a.first_in.strftime("%H:%M"), a.last_out.strftime("%H:%M"), a.worked_minutes, a.late_minutes, a.flags)
                for a in (rows[first], rows[second])]

    expected = [("present", "22:05", "06:02", 477, 0, []), ("present", "22:25", "06:10", 465, 25, ["late"])]
    assert nights() == expected
    assert client.post(f"{ATT}/process", headers=demo["hr"], json={"start": first.isoformat(), "end": third.isoformat()}).status_code == 200
    assert nights() == expected  # processing again gives the same nights
    row = sample.scalar(select(AttendanceDay).where(AttendanceDay.employee_id == guard.id, AttendanceDay.day == second))
    fixed = client.patch(f"{ATT}/days/{row.id}", headers=demo["hr"], json={"status": "present", "first_in": "22:00", "last_out": "06:00",
                                                                           "note": "Reader was down at 22:00"})
    assert fixed.status_code == 200 and fixed.json()["worked_minutes"] == 480, fixed.text  # a correction across midnight


def test_3_05_payslip_generation(client, demo, sample):
    """3.5 Payslip generation (AI, 90%): monthly payroll (salary, overtime, claims, PF, ESIC, PT) and payslip PDFs."""
    run = draft_run(sample)
    res = client.post(f"{PAY}/runs/{run.id}/compute", headers=demo["hr"])
    assert res.status_code == 200, res.text
    slips = items(client.get(f"{PAY}/runs/{run.id}/payslips", headers=demo["hr"], params={"page_size": 100}).json())
    assert len(slips) >= 40
    # gross has the salary for the paid days and the overtime; net = gross + reimbursements - PF - ESIC - PT
    assert all(s["gross"] == pytest.approx(sum(v for k, v in s["earnings"].items() if k != "reimbursements"), abs=1) for s in slips)
    assert all(s["net_pay"] == pytest.approx(max(0, s["gross"] + s["earnings"]["reimbursements"] - sum(s["deductions"].values())), abs=1) for s in slips)
    assert any(s["deductions"]["pf"] > 0 for s in slips) and any(s["deductions"]["esic"] > 0 for s in slips) and any(s["deductions"]["pt"] > 0 for s in slips)
    assert any(s["earnings"].get("overtime", 0) > 0 for s in slips) and any(s["earnings"].get("reimbursements", 0) > 0 for s in slips)
    assert client.post(f"{PAY}/runs/{run.id}/review", headers=demo["hr"]).status_code == 200
    assert client.post(f"{PAY}/runs/{run.id}/lock", headers=demo["hr"]).status_code == 200
    mine = client.get(f"{PAY}/payslips", headers=demo["employee"]).json()
    latest = next(s for s in items(mine) if (s.get("year"), s.get("month")) == (run.year, run.month) or s.get("run_id") == run.id)
    got = client.get(f"{PAY}/payslips/{latest['id']}/pdf", headers=demo["employee"])
    assert got.status_code == 200 and got.content.startswith(b"%PDF")


def test_3_06_reimbursement_processing(client, demo, sample):
    """3.6 Reimbursement processing (AI, 80%): bill reading and policy checks; approved claims are paid with the salary."""
    run = draft_run(sample)
    bill_day = date(run.year, run.month, 25)
    bill = pdf(["CITY PHARMACY", "Invoice 2026/889", f"Bill date: {bill_day:%d/%m/%Y}", "Grand Total: Rs. 1,450.00"])
    scan = client.post(f"{CLAIMS}/scan", headers=demo["employee"], files={"file": ("bill.pdf", bill)})
    assert scan.status_code == 200 and scan.json()["amount"] == 1450 and scan.json()["date"] == bill_day.isoformat(), scan.text
    res = client.post(f"{CLAIMS}/reimbursement", headers=demo["employee"], files={"file": ("bill.pdf", bill)},
                      data={"category": "medical", "amount": "1450", "bill_date": bill_day.isoformat(), "description": "Medicines"})
    assert res.status_code == 201, res.text
    claim = res.json()
    assert claim["ocr"]["amount"] == 1450 and claim["status"] == "pending" and claim["amount_eligible"] > 0
    assert approve_all(client, demo, claim["approval_request_id"])["status"] == "approved"
    asha = employee(sample, "employee@example.com")
    client.post(f"{PAY}/runs/{run.id}/compute", headers=demo["hr"])
    slip = next(s for s in items(client.get(f"{PAY}/runs/{run.id}/payslips", headers=demo["hr"], params={"page_size": 100}).json())
                if s["employee"]["id"] == asha.id)
    sample.expire_all()
    approved = sample.get(Claim, claim["id"]).amount_approved
    assert slip["earnings"]["reimbursements"] >= approved > 0
    client.post(f"{PAY}/runs/{run.id}/review", headers=demo["hr"])
    client.post(f"{PAY}/runs/{run.id}/lock", headers=demo["hr"])
    sample.expire_all()
    assert sample.get(Claim, claim["id"]).status == "paid"


def test_3_07_overtime_validation(client, demo, sample):
    """3.7 Overtime validation (manual): overtime found in the attendance waits for the manager's approval."""
    asha = employee(sample, "employee@example.com")
    entry = OvertimeEntry(employee_id=asha.id, day=last_workday(), minutes=120, reason="Release night")
    sample.add(entry)
    sample.commit()
    pending = items(client.get(f"{ATT}/overtime", headers=demo["manager"], params={"status": "pending"}).json())
    assert entry.id in [o["id"] for o in pending]
    assert client.post(f"{ATT}/overtime/{entry.id}/decide", headers=demo["employee"], json={"decision": "approved"}).status_code == 403
    res = client.post(f"{ATT}/overtime/{entry.id}/decide", headers=demo["manager"], json={"decision": "approved"})
    assert res.status_code == 200 and res.json()["status"] == "approved"
    # last month's approved overtime is in last month's payroll
    run = draft_run(sample)
    paid = sample.scalars(select(OvertimeEntry).where(OvertimeEntry.status == "approved", OvertimeEntry.day >= date(run.year, run.month, 1))).all()
    slips = {s["employee"]["id"]: s for s in items(client.get(f"{PAY}/runs/{run.id}/payslips", headers=demo["hr"], params={"page_size": 100}).json())}
    with_ot = [o for o in paid if o.day.month == run.month and o.employee_id in slips]
    assert with_ot and all(slips[o.employee_id]["earnings"].get("overtime", 0) > 0 for o in with_ot)


def test_3_08_payroll_auditing(client, demo, sample):
    """3.8 Payroll auditing (manual): runs go Draft -> Reviewed -> Locked, so HR checks them first."""
    run = draft_run(sample)
    assert client.post(f"{PAY}/runs/{run.id}/lock", headers=demo["hr"]).status_code == 400  # not reviewed yet
    assert client.post(f"{PAY}/runs/{run.id}/review", headers=demo["hr"]).json()["status"] == "reviewed"
    assert client.post(f"{PAY}/runs/{run.id}/compute", headers=demo["hr"]).status_code == 400  # reviewed: no silent changes
    assert client.post(f"{PAY}/runs/{run.id}/reopen", headers=demo["hr"]).status_code == 200  # back to draft for a correction
    client.post(f"{PAY}/runs/{run.id}/review", headers=demo["hr"])
    assert client.post(f"{PAY}/runs/{run.id}/lock", headers=demo["hr"]).json()["status"] == "locked"
    assert client.post(f"{PAY}/runs/{run.id}/compute", headers=demo["hr"]).status_code == 400
    assert client.post(f"{PAY}/runs/{run.id}/unlock", headers=demo["hr"], json={"reason": "Wrong overtime"}).status_code == 403  # Admin only
    assert client.get(f"{PAY}/runs", headers=demo["manager"]).status_code == 403


def test_3_09_travel_and_daily_allowance(client, demo):
    """3.9 Travel allowance and daily allowance processing (AI, 80%): travel claims checked against the TA/DA policy."""
    end = last_workday()
    trip = {"destination": "Delhi", "from_date": (end - timedelta(days=2)).isoformat(), "to_date": end.isoformat(), "city_tier": "A",
            "mode": "air", "fare": 18000, "lodging": 10000}
    prev = client.post(f"{CLAIMS}/travel/preview", headers=demo["employee"], json=trip)
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert p["days"] == 3 and p["eligible"] < p["claimed"] and "capped" in p["flags"]  # over the policy: capped, with reasons
    res = client.post(f"{CLAIMS}/travel", headers=demo["employee"], data={k: str(v) for k, v in trip.items()})
    assert res.status_code == 201 and res.json()["amount_eligible"] == p["eligible"] and res.json()["approval_request_id"], res.text


# ======================================================================================================================
# 4. Planning and Workforce Oversight
# ======================================================================================================================
def test_4_01_headcount_planning(client, demo, sample):
    """4.1 Headcount planning (manual): planned headcount per department and year, against the actual."""
    year = date.today().year
    eng = lookup(sample, Department, "ENG")
    assert client.put(f"{WF}/headcount", headers=demo["hr"], json={"year": year, "department_id": eng.id, "planned": 40}).status_code == 200
    rows = client.get(f"{WF}/headcount", headers=demo["hr"], params={"year": year}).json()
    row = next(r for r in items(rows) if r["department"]["id"] == eng.id and r["project"] is None)
    actual = sample.scalar(select(func.count()).select_from(Employee).where(Employee.department_id == eng.id, Employee.status.in_(("active", "notice"))))
    assert row["planned"] == 40 and row["actual"] == actual and row["gap"] == 40 - actual


def test_4_02_skill_mapping(client, demo, sample):
    """4.2 Skill mapping (manual): each employee's skills, level 1 to 5."""
    asha = employee(sample, "employee@example.com")
    skill = sample.scalar(select(SkillDictionary).where(SkillDictionary.name == "Python"))
    assert client.put(f"{WF}/skills/{asha.id}", headers=demo["manager"], json={"skill_id": skill.id, "level": 4}).status_code == 200
    m = client.get(f"{WF}/skills/matrix", headers=demo["hr"], params={"search": "Asha", "page_size": 50}).json()
    row = next(e for e in m["employees"] if e["id"] == asha.id)
    assert row["levels"][str(skill.id)] == 4
    assert client.put(f"{WF}/skills/{asha.id}", headers=demo["manager"], json={"skill_id": skill.id, "level": 6}).status_code == 422


def test_4_03_forecasting(client, demo):
    """4.3 Forecasting (AI, 70%): headcount and hiring forecasts (Holt-Winters)."""
    train(client, demo, "forecast")
    f = client.get(f"{AN}/forecast", headers=demo["hr"], params={"months": 6}).json()
    assert f["status"] == "ok" and len(f["forecast"]) == 6, f
    assert all(p["headcount"] >= 0 and "hires" in p for p in f["forecast"])
    assert f["summary"]["hires"] >= 0 and f["departments"]  # hires needed, overall and per department


def test_4_04_site_tracking(client, demo, sample):
    """4.4 Site tracking (manual): employees per site, from the employee records."""
    sites = items(client.get(f"{WF}/sites", headers=demo["hr"]).json())
    working = sample.scalar(select(func.count()).select_from(Employee).where(Employee.status != "exited", Employee.anonymized.is_(False)))
    assert len([s for s in sites if s["site"]["name"] != "No site"]) >= 2 and sum(s["total"] for s in sites) == working, sites
    amd = lookup(sample, Site, "AMD")
    at_amd = sample.scalar(select(func.count()).select_from(Employee).where(Employee.site_id == amd.id, Employee.status != "exited"))
    assert next(s for s in sites if s["site"]["id"] == amd.id)["total"] == at_amd


def test_4_05_movement_tracking(client, demo, sample):
    """4.5 Movement tracking (manual): site and project transfers, with history."""
    asha = employee(sample, "employee@example.com")
    to_site = next(s for s in sample.scalars(select(Site)) if s.id != asha.site_id)
    res = client.post(f"{WF}/movements", headers=demo["hr"], json={"employee_id": asha.id, "to_site_id": to_site.id,
                                                                   "effective_date": date.today().isoformat(), "reason": "Client project"})
    assert res.status_code == 201, res.text
    sample.expire_all()
    assert sample.get(Employee, asha.id).site_id == to_site.id
    history = items(client.get(f"{WF}/movements", headers=demo["hr"]).json())
    assert any(m["employee"]["id"] == asha.id and m["to_site"]["id"] == to_site.id for m in history)


def test_4_06_utilization_monitoring(client, demo, sample):
    """4.6 Utilization monitoring (AI, 70%): billable and bench time, with alerts for low utilization."""
    from app.services.analytics import utilization

    asha = employee(sample, "employee@example.com")
    current = sample.scalar(select(BillableStatus).where(BillableStatus.employee_id == asha.id, BillableStatus.end_date.is_(None)))
    since = current.start_date + timedelta(days=1)  # a new status starts after the current one
    assert (date.today() - since).days > 30
    res = client.post(f"{WF}/billability", headers=demo["hr"], json={"employee_id": asha.id, "status": "bench", "start_date": since.isoformat()})
    assert res.status_code in (200, 201), res.text
    use = client.get(f"{AN}/utilization", headers=demo["hr"]).json()
    assert use["trend"] and "billable_pct" in use["total"]
    assert any(a["key"] == f"bench:{asha.id}" for a in use["alerts"]), use["alerts"]
    hr_user = user(sample, "hr@example.com")
    before = sample.scalar(select(func.count()).select_from(Notification).where(Notification.user_id == hr_user.id))
    assert utilization.send_alerts(sample) >= 1
    sample.commit()
    assert sample.scalar(select(func.count()).select_from(Notification).where(Notification.user_id == hr_user.id)) == before + 1


def test_4_07_bench_and_billable_tracking(client, demo, sample):
    """4.7 Bench and billable tracking (manual): billable, bench and non-billable periods per employee."""
    asha = employee(sample, "employee@example.com")
    start = date.today() - timedelta(days=20)
    res = client.post(f"{WF}/billability", headers=demo["hr"], json={"employee_id": asha.id, "status": "non_billable", "start_date": start.isoformat()})
    assert res.status_code in (200, 201), res.text
    out = client.get(f"{WF}/billability", headers=demo["hr"]).json()
    assert {"billable", "bench", "non_billable"} <= set(out["summary"])
    mine = next(r for r in items(out) if r["employee"]["id"] == asha.id)
    assert mine["status"] == "non_billable"


def test_4_08_training_coordination(client, demo, sample):
    """4.8 Training coordination (manual): training calendar, nominations and attendance."""
    asha = employee(sample, "employee@example.com")
    t = client.post(f"{WF}/trainings", headers=demo["hr"], json={"title": "Secure coding", "starts_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
                                                               "capacity": 10, "trainer": "AppSec team"})
    assert t.status_code == 201, t.text
    t = client.post(f"{WF}/trainings/{t.json()['id']}/nominate", headers=demo["manager"], json={"employee_ids": [asha.id]}).json()
    assert [n["employee"]["id"] for n in t["nominations"]] == [asha.id]
    listed = items(client.get(f"{WF}/trainings", headers=demo["hr"]).json())
    assert any(x["id"] == t["id"] for x in listed)
    n = t["nominations"][0]
    assert client.patch(f"{WF}/nominations/{n['id']}", headers=demo["hr"], json={"status": "attended"}).status_code == 200


def test_4_09_gap_analysis(client, demo, sample):
    """4.9 Gap analysis (manual): skills each department needs against the skills matrix."""
    eng = lookup(sample, Department, "ENG")
    skill = sample.scalar(select(SkillDictionary).where(SkillDictionary.name == "Kubernetes"))
    res = client.post(f"{WF}/requirements", headers=demo["hr"], json={"skill_id": skill.id, "department_id": eng.id, "min_level": 4, "needed": 6})
    assert res.status_code == 201, res.text
    rows = items(client.get(f"{WF}/gaps", headers=demo["hr"]).json())
    row = next(r for r in rows if r["skill"]["name"] == "Kubernetes" and r["department"] and r["department"]["id"] == eng.id)
    assert row["needed"] == 6 and row["gap"] == 6 - row["available"] and row["status"] in ("short", "met")


def test_4_10_training_effectiveness_tracking(client, demo, sample):
    """4.10 Training effectiveness tracking (manual): scores before and after each training, and feedback."""
    asha, vikram = employee(sample, "employee@example.com"), employee(sample, "manager@example.com")
    t = client.post(f"{WF}/trainings", headers=demo["hr"], json={"title": "SQL basics", "starts_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
                                                               "capacity": 5}).json()
    t = client.post(f"{WF}/trainings/{t['id']}/nominate", headers=demo["hr"], json={"employee_ids": [asha.id, vikram.id]}).json()
    a, b = t["nominations"]
    client.patch(f"{WF}/nominations/{a['id']}", headers=demo["hr"], json={"status": "attended", "pre_score": 40, "post_score": 80, "feedback_rating": 5})
    out = client.patch(f"{WF}/nominations/{b['id']}", headers=demo["hr"], json={"status": "attended", "pre_score": 60, "post_score": 70, "feedback_rating": 4}).json()
    e = out["effectiveness"]
    assert (e["avg_pre"], e["avg_post"], e["avg_gain"], e["avg_feedback"], e["improved"]) == (50, 75, 25, 4.5, 2)


# ======================================================================================================================
# 5. Analytics and Monitoring
# ======================================================================================================================
def test_5_01_attrition_monitoring(client, demo, sample):
    """5.1 Attrition monitoring (AI, 70%): risk of resigning with reasons (XGBoost); HR and Admin only; consent respected."""
    from app.services.analytics.attrition import FEATURES

    assert not {"gender", "age", "date_of_birth", "religion", "caste", "marital_status"} & set(FEATURES)
    train(client, demo, "attrition")
    a = client.get(f"{AN}/attrition", headers=demo["hr"]).json()
    assert a["summary"]["scored"] > 20 and a["importance"]
    people = items(client.get(f"{AN}/attrition/employees", headers=demo["hr"], params={"page_size": 100}).json())
    top = people[0]
    detail = client.get(f"{AN}/attrition/{top['id']}", headers=demo["hr"]).json()
    assert detail["factors"] and all(f["text"] for f in detail["factors"])
    assert client.get(f"{AN}/attrition", headers=demo["manager"]).status_code == 403
    assert client.get(f"{AN}/attrition", headers=demo["employee"]).status_code == 403
    res = client.post(f"{API}/privacy/consents/{top['id']}", headers=demo["hr"], json={"purpose": "analytics", "granted": False})
    assert res.status_code == 200, res.text
    assert client.get(f"{AN}/attrition/{top['id']}", headers=demo["hr"]).status_code == 404  # refused: no score


def test_5_02_turnaround_time_tracking(client, demo):
    """5.2 Turnaround time tracking (manual): hiring, onboarding, approvals and grievances against HR's targets."""
    t = client.get(f"{AN}/turnaround", headers=demo["hr"]).json()
    by = {p["key"]: p for p in t["processes"]}
    assert set(by) == {"hiring", "requisition", "onboarding", "approvals", "grievances"}
    assert all(p["target"] for p in by.values()) and by["hiring"]["closed"] > 0 and by["approvals"]["closed"] > 0


def test_5_03_cost_analysis(client, demo):
    """5.3 Cost analysis (AI, 80%): employer cost by department and project; unusual payroll costs flagged (Isolation Forest)."""
    train(client, demo, "anomaly")
    c = client.get(f"{AN}/costs", headers=demo["hr"]).json()
    assert c["has_data"] and c["departments"] and c["projects"] and c["anomaly_status"]["state"] == "ready", c.get("anomaly_status")
    assert round(sum(d["share"] for d in c["departments"])) == 100
    assert "anomalies" in c
    assert client.get(f"{AN}/costs", headers=demo["employee"]).status_code == 403


def test_5_04_utilization_analysis(client, demo):
    """5.4 Utilization analysis (AI, 80%): billable days out of billable and bench days, and its trend."""
    u = client.get(f"{AN}/utilization", headers=demo["hr"]).json()
    total = u["total"]
    assert total["billable_pct"] == round(total["billable"] / (total["billable"] + total["bench"]) * 100, 1)
    assert len(u["trend"]) >= 3 and u["departments"]


def test_5_05_payroll_cost_analysis(client, demo, sample):
    """5.5 Payroll cost analysis (AI, 80%): cost from reviewed and locked payroll runs and settlements, and its trend."""
    run = draft_run(sample)
    label = date(run.year, run.month, 1).strftime("%b %y")
    before = client.get(f"{AN}/costs", headers=demo["hr"]).json()
    assert label in before["draft_months"]  # a draft run is not counted
    client.post(f"{PAY}/runs/{run.id}/review", headers=demo["hr"])
    after = client.get(f"{AN}/costs", headers=demo["hr"]).json()
    assert label not in after["draft_months"] and after["total"] > before["total"]
    assert [t for t in after["trend"] if t["label"] == label][0]["total"] > 0


# ======================================================================================================================
# 6. Employee Relations and Performance Management
# ======================================================================================================================
def test_6_01_engagement_surveys(client, demo, sample):
    """6.1 Engagement surveys (AI, 70%): anonymous answers; sentiment of the comments (VADER) and topics."""
    s = client.post(f"{REL}/surveys", headers=demo["hr"], json={"title": "December pulse", "anonymous": True, "questions": [
        {"text": "How happy are you at work?", "kind": "rating"}, {"text": "Anything to share?", "kind": "text", "required": False}]}).json()
    assert client.post(f"{REL}/surveys/{s['id']}/status", headers=demo["hr"], json={"status": "open"}).status_code == 200
    q = {x["kind"]: str(x["id"]) for x in s["questions"]}
    for who, score, text in (("employee", 5, "I love my team, the manager is great"), ("manager", 2, "The workload is terrible and I feel exhausted"),
                             ("hr", 4, "Good place, the workload is high at month end")):
        assert client.post(f"{REL}/surveys/{s['id']}/responses", headers=demo[who], json={"answers": {q["rating"]: score, q["text"]: text}}).status_code == 201
    res = client.get(f"{REL}/surveys/{s['id']}/results", headers=demo["hr"]).json()
    text_q = next(x for x in res["questions"] if x["kind"] == "text")
    assert res["responses"] == 3 and text_q["sentiment"]["positive"] >= 1 and text_q["sentiment"]["negative"] >= 1
    assert any(t["term"] == "workload" for t in text_q.get("topics", res.get("topics", [])))


def test_6_02_performance_feedback_collection(client, demo, sample):
    """6.2 Performance feedback collection (manual): feedback recorded in the app."""
    asha = employee(sample, "employee@example.com")
    res = client.post(f"{REL}/feedback", headers=demo["manager"], json={"employee_id": asha.id, "kind": "praise", "text": "Great sprint demo!"})
    assert res.status_code == 201, res.text
    assert "Great sprint demo!" in [f["text"] for f in client.get(f"{REL}/feedback", headers=demo["employee"]).json()]


def test_6_03_grievance_logging(client, demo, sample):
    """6.3 Grievance logging (AI, 60%): suggests category and priority; HR can change them, which improves later suggestions."""
    s = client.post(f"{REL}/grievances/classify", headers=demo["employee"], json={"text": "A senior keeps harassing me with sexual comments"}).json()
    assert s["category"] == "harassment" and s["priority"] == "high"
    g = client.post(f"{REL}/grievances", headers=demo["employee"], json={"subject": "Canteen food", "anonymous": True,
                                                                        "description": "The canteen food has been stale for a week and people fell sick."}).json()
    assert g["category"] and g["priority"]
    hr_view = client.get(f"{REL}/grievances/{g['id']}", headers=demo["hr"]).json()
    assert hr_view["employee"] is None  # anonymous: HR can't see who filed it
    examples = sample.scalar(select(func.count()).select_from(GrievanceExample))
    upd = client.patch(f"{REL}/grievances/{g['id']}", headers=demo["hr"], json={"category": "facilities", "priority": "medium", "status": "in_progress"}).json()
    assert upd["classified_by"] == "hr" and upd["category"] == "facilities"
    assert sample.scalar(select(func.count()).select_from(GrievanceExample)) == examples + 1  # becomes training data


def test_6_04_engagement_event_coordination(client, demo):
    """6.4 Engagement event coordination (manual): events with participants."""
    e = client.post(f"{REL}/events", headers=demo["hr"], json={"title": "Annual sports day", "event_date": (date.today() + timedelta(days=20)).isoformat(),
                                                               "location": "Pune campus", "budget": 50000})
    assert e.status_code == 201, e.text
    for who, answer in (("employee", "yes"), ("manager", "maybe")):
        assert client.post(f"{REL}/events/{e.json()['id']}/rsvp", headers=demo[who], json={"rsvp": answer}).status_code == 200
    ev = next(x for x in items(client.get(f"{REL}/events", headers=demo["employee"]).json()) if x["id"] == e.json()["id"])
    assert (ev["going"], ev["maybe"], ev["my_rsvp"]) == (1, 1, "yes"), ev


def test_6_05_appraisal_management(client, demo, sample):
    """6.5 Appraisal management (manual): appraisal cycles with self and manager reviews."""
    cyc = client.post(f"{REL}/cycles", headers=demo["hr"], json={"name": "Test cycle", "period_start": "2026-07-01", "period_end": "2026-12-31",
                                                                 "weights": {"kpi": 70, "competency": 30}, "competencies": ["Teamwork"]})
    assert cyc.status_code == 201, cyc.text
    launched = client.post(f"{REL}/cycles/{cyc.json()['id']}/launch", headers=demo["hr"]).json()
    assert launched["status"] == "active" and launched["total"] >= 30
    mine = items(client.get(f"{REL}/appraisals", headers=demo["employee"], params={"cycle_id": cyc.json()["id"]}).json())[0]
    scores = {str(k["id"]): 4 for k in mine["kpis"]}
    assert scores, "no KPIs for the demo employee's role"
    assert client.post(f"{REL}/appraisals/{mine['id']}/self", headers=demo["employee"], json={"scores": scores, "comments": "Shipped payroll fixes", "submit": True}).status_code == 200
    done = client.post(f"{REL}/appraisals/{mine['id']}/manager", headers=demo["manager"],
                       json={"scores": scores, "competency_scores": {"Teamwork": 5}, "submit": True}).json()
    assert done["score"] == 4.3 and done["rating"]  # 4 x 0.7 + 5 x 0.3


def test_6_06_rating_calculations(client, demo):
    """6.6 Rating calculations (manual): rating from KPI and competency scores with HR's weights and bands."""
    r = client.get(f"{REL}/ratings/preview", headers=demo["hr"], params={"kpi": 4, "competency": 3, "self_score": 4}).json()
    assert r["score"] == pytest.approx(3.7, abs=0.01) and r["rating"], r  # default weights 70/30


def test_6_07_increment_planning(client, demo, sample):
    """6.7 Increment planning (manual): proposals go through approval; approval updates the salary structure."""
    asha = employee(sample, "employee@example.com")
    ctc = asha.salary_structure["ctc_annual"]
    p = client.post(f"{REL}/increments", headers=demo["hr"], json={"employee_id": asha.id, "percent": 10, "effective_date": date.today().isoformat()})
    assert p.status_code == 201, p.text
    assert approve_all(client, demo, p.json()["approval_request_id"])["status"] == "approved"
    sample.expire_all()
    assert sample.get(Employee, asha.id).salary_structure["ctc_annual"] == round(ctc * 1.1)


@pytest.mark.parametrize("kind", ["issue", "conflict", "retention"])
def test_6_08_to_6_10_case_registers(client, demo, sample, kind):
    """6.8 Issue handling, 6.9 Conflict resolution, 6.10 Retention efforts (manual): case registers."""
    asha = employee(sample, "employee@example.com")
    c = client.post(f"{REL}/cases", headers=demo["hr"], json={"kind": kind, "title": f"Test {kind}", "employee_ids": [asha.id], "priority": "high"})
    assert c.status_code == 201, c.text
    cid = c.json()["id"]
    assert client.post(f"{REL}/cases/{cid}/notes", headers=demo["hr"], json={"body": "Met the employee."}).status_code in (200, 201)
    assert client.patch(f"{REL}/cases/{cid}", headers=demo["hr"], json={"status": "resolved", "outcome": "Agreed on next steps"}).json()["status"] == "resolved"
    assert cid in [x["id"] for x in items(client.get(f"{REL}/cases", headers=demo["hr"], params={"kind": kind}).json())]
    assert client.get(f"{REL}/cases", headers=demo["employee"]).status_code == 403


def test_6_11_kpi_definition(client, demo, sample):
    """6.11 Key Performance Indicator definition (manual): KPIs for each role or designation."""
    se = lookup(sample, Designation, "SE")
    res = client.post(f"{REL}/kpis", headers=demo["hr"], json={"designation_id": se.id, "name": "Code review turnaround", "target": "Within 1 day", "weight": 2})
    assert res.status_code == 201, res.text
    kpis = items(client.get(f"{REL}/kpis", headers=demo["hr"], params={"designation_id": se.id}).json())
    assert any(k["name"] == "Code review turnaround" for k in kpis)
    assert client.put(f"{REL}/kpis/{res.json()['id']}", headers=demo["hr"], json={"designation_id": se.id, "name": "Code review turnaround",
                                                                                   "target": "Within 4 hours", "weight": 2}).status_code == 200


# ======================================================================================================================
# 7. Compliance and Exit Management
# ======================================================================================================================
def locked_run(client, demo, sample) -> dict:
    run = draft_run(sample)
    client.post(f"{PAY}/runs/{run.id}/compute", headers=demo["hr"])
    assert client.post(f"{PAY}/runs/{run.id}/review", headers=demo["hr"]).status_code == 200
    res = client.post(f"{PAY}/runs/{run.id}/lock", headers=demo["hr"])
    assert res.status_code == 200, res.text
    return res.json()


def file_text(client, demo, run: dict, kind: str) -> str:
    """The text of a statutory file of the run; for an Excel file, the text of its cells."""
    f = next(f for f in run["files"] if f["kind"] == kind)
    res = client.get(f"{COMP}/files/{f['id']}/download", headers=demo["hr"])
    assert res.status_code == 200
    if res.content.startswith(b"PK"):
        import openpyxl

        book = openpyxl.load_workbook(io.BytesIO(res.content), read_only=True)
        return "\n".join(" | ".join(str(c) for c in row if c is not None) for ws in book.worksheets for row in ws.iter_rows(values_only=True))
    return res.text


def test_7_01_provident_fund_compliance(client, demo, sample):
    """7.1 Provident Fund compliance (AI, 90%): PF in the payroll, the PF ECR file and challan."""
    run = locked_run(client, demo, sample)
    assert "pf" in {c["kind"] for c in run["challans"]}
    ecr = [line.split("#~#") for line in file_text(client, demo, run, "pf_ecr").splitlines() if "#~#" in line]
    assert len(ecr) >= 30 and all(len(f) == 11 for f in ecr)
    assert all(int(f[6]) <= 1800 for f in ecr)  # 12% of at most Rs 15,000


def test_7_02_esic_compliance(client, demo, sample):
    """7.2 Employee State Insurance Corporation compliance (AI, 90%): ESIC in the payroll, the ESIC file and challan."""
    run = locked_run(client, demo, sample)
    assert "esic" in {c["kind"] for c in run["challans"]}
    text = file_text(client, demo, run, "esic")  # the ESIC portal's Excel upload file
    assert "Ramesh" in text or "RAMESH" in text, text[:400]  # low-wage staff are covered


def test_7_03_professional_tax_handling(client, demo, sample):
    """7.3 Professional Tax handling (AI, 90%): each state's PT slabs; PT register and challan."""
    run = locked_run(client, demo, sample)
    assert "pt" in {c["kind"] for c in run["challans"]}
    slips = items(client.get(f"{PAY}/runs/{run['id']}/payslips", headers=demo["hr"], params={"page_size": 100}).json())
    states = {s["statutory"]["pt_state"] for s in slips}
    assert len(states) >= 2, states  # Gujarat for the Ahmedabad plant, other states for other sites
    text = file_text(client, demo, run, "pt_register")
    assert "Gujarat" in text


def test_7_04_audit_record_maintenance(client, demo, sample):
    """7.4 Audit record maintenance (AI, 90%): statutory files, challans and registers per run; the audit log records every change."""
    run = locked_run(client, demo, sample)
    assert {"pf_ecr", "esic", "pt_register", "salary_register", "salary_register_pdf"} <= {f["kind"] for f in run["files"]}
    files = items(client.get(f"{COMP}/files", headers=demo["hr"]).json())
    assert len({f.get("run_id") or (f.get("run") or {}).get("id") for f in files}) >= 3  # the two earlier months too
    asha = employee(sample, "employee@example.com")
    client.patch(f"{API}/employees/{asha.id}", headers=demo["hr"], json={"phone": "+91 9876501234"})
    log = items(client.get(f"{API}/audit", headers=demo["admin"], params={"entity_type": "employees"}).json())
    assert any(e["action"] == "update" and str(e["entity_id"]) == str(asha.id) for e in log)


def test_7_05_contractor_document_management(client, demo, sample):
    """7.5 Contractor document management (manual): contractor documents with expiry alerts."""
    con = client.post(f"{EXIT}/contractors", headers=demo["hr"], json={"name": "BrightLight Electricals"})
    assert con.status_code == 201, con.text
    doc = client.post(f"{EXIT}/contractors/{con.json()['id']}/documents", headers=demo["hr"],
                      data={"doc_type": "labour_licence", "expiry_date": (date.today() + timedelta(days=12)).isoformat()},
                      files={"file": ("licence.pdf", io.BytesIO(pdf(["Labour licence", "BrightLight"])), "application/pdf")})
    assert doc.status_code == 201 and doc.json()["expiring"] >= 1, doc.text
    hr_user = user(sample, "hr@example.com")
    assert sample.scalar(select(Notification).where(Notification.user_id == hr_user.id, Notification.title.like("%BrightLight%")))
    listed = items(client.get(f"{EXIT}/contractors", headers=demo["hr"]).json())
    assert {"SecureGuard Services", "BrightLight Electricals"} <= {c["name"] for c in listed}


def test_7_06_labour_law_tracking(client, demo):
    """7.6 Labour law tracking (manual): register of labour law updates."""
    body = {"title": "Minimum wages revised", "category": "other", "jurisdiction": "Gujarat", "effective_from": (date.today() + timedelta(days=30)).isoformat(),
            "action": "Update the salary structures"}
    law = client.post(f"{EXIT}/labour-laws", headers=demo["hr"], json=body)
    assert law.status_code == 201, law.text
    listed = items(client.get(f"{EXIT}/labour-laws", headers=demo["hr"]).json())
    assert "Minimum wages revised" in {x["title"] for x in listed} and len(listed) >= 4


def test_7_07_resignation_handling(client, demo, sample):
    """7.7 Resignation handling (AI, 80%): notice period and last working day from the exit policy; clearance per department."""
    p = client.get(f"{EXIT}/preview", headers=demo["employee"]).json()
    assert p["notice_days"] > 0 and p["last_working_day"] == (date.today() + timedelta(days=p["notice_days"])).isoformat()
    c = client.post(f"{EXIT}/resign", headers=demo["employee"], json={"reason": "Higher studies"})
    assert c.status_code == 201, c.text
    assert approve_all(client, demo, c.json()["approval_request_id"])["status"] == "approved"
    case = client.get(f"{EXIT}/cases/{c.json()['id']}", headers=demo["hr"]).json()
    assert case["status"] == "notice" and [x["department"] for x in case["clearances"]] == ["it", "finance", "admin", "manager"]
    sample.expire_all()
    assert employee(sample, "employee@example.com").status == "notice"


def accepted_exit(client, demo) -> dict:
    c = client.post(f"{EXIT}/resign", headers=demo["employee"], json={"reason": "Relocating"}).json()
    approve_all(client, demo, c["approval_request_id"])
    return client.get(f"{EXIT}/cases/{c['id']}", headers=demo["hr"]).json()


def test_7_08_knowledge_transfer_documentation(client, demo, sample):
    """7.8 Knowledge transfer documentation (manual): items and documents for each exit."""
    case = accepted_exit(client, demo)
    vikram = employee(sample, "manager@example.com")
    r = client.post(f"{EXIT}/cases/{case['id']}/kt", headers=demo["employee"], json={"title": "Payroll module runbook", "recipient_id": vikram.id})
    assert r.status_code in (200, 201), r.text
    item = r.json()["kt_items"][0]
    up = client.post(f"{EXIT}/kt/{item['id']}/documents", headers=demo["employee"], files={"file": ("runbook.pdf", io.BytesIO(pdf(["Runbook"])), "application/pdf")})
    assert up.status_code == 201, up.text
    assert "Payroll module runbook" in [k["title"] for k in client.get(f"{EXIT}/kt/mine", headers=demo["manager"]).json()]


def test_7_09_full_and_final_settlement(client, demo, sample):
    """7.9 Full and final settlement (AI, 90%): held salary, claims, leave encashment, gratuity and recoveries."""
    case = sample.scalars(select(ExitCase).where(ExitCase.status == "notice", ExitCase.last_working_day <= date.today()).order_by(ExitCase.id)).first()
    assert case is not None, "the demo has an exit ready for settlement"
    out = client.post(f"{EXIT}/cases/{case.id}/settlement", headers=demo["hr"])
    assert out.status_code == 200, out.text
    s = out.json()["settlement"]
    labels = {x["label"] for x in s["earnings"]} | {x["label"] for x in s["deductions"]}
    assert any(label.startswith("Salary") for label in labels) and "IT recovery" in labels
    assert s["net"] == pytest.approx(s["total_earnings"] - s["total_deductions"])
    sub = client.post(f"{EXIT}/cases/{case.id}/settlement/submit", headers=demo["hr"])
    assert sub.status_code == 200, sub.text
    assert approve_all(client, demo, sub.json()["settlement"]["approval_request_id"])["status"] == "approved"
    sample.expire_all()
    assert sample.get(Employee, case.employee_id).status == "exited"
    veteran = sample.scalars(select(ExitCase).where(ExitCase.kind == "retirement", ExitCase.status == "completed")).first()
    detail = client.get(f"{EXIT}/cases/{veteran.id}", headers=demo["hr"]).json()
    assert "Gratuity" in {x["label"] for x in detail["settlement"]["earnings"]}  # long service: gratuity


def test_7_10_exit_letter_generation(client, demo, sample):
    """7.10 Exit letter generation (AI, 90%): relieving and experience letters as PDFs."""
    case = sample.scalars(select(ExitCase).where(ExitCase.kind == "retirement", ExitCase.status == "completed")).first()
    for kind in ("relieving", "experience"):
        draft = client.get(f"{EXIT}/cases/{case.id}/letters/{kind}/draft", headers=demo["hr"]).json()["body"]
        assert case.employee.first_name in draft and "{" not in draft
        assert client.post(f"{EXIT}/cases/{case.id}/letters/{kind}", headers=demo["hr"], json={"body": draft}).status_code == 201
        got = client.get(f"{EXIT}/cases/{case.id}/letters/{kind}/download", headers=demo["hr"])
        assert got.status_code == 200 and got.content.startswith(b"%PDF")


def test_7_11_exit_interview_management(client, demo):
    """7.11 Exit interview management (manual): private interviews; only HR and Admin see the answers."""
    case = accepted_exit(client, demo)
    url = f"{EXIT}/cases/{case['id']}/interview"
    body = {"primary_reason": "career_growth", "reasons": ["better_pay"], "ratings": {"manager": 4}, "would_recommend": True, "comments": "PRIVATE-NOTE"}
    assert client.put(url, headers=demo["employee"], json=body).status_code == 200
    assert client.get(url, headers=demo["manager"]).status_code == 403
    assert "PRIVATE-NOTE" not in client.get(f"{EXIT}/cases/{case['id']}", headers=demo["manager"]).text
    assert client.get(url, headers=demo["hr"]).json()["comments"] == "PRIVATE-NOTE"
    assert client.get(f"{EXIT}/interviews/summary", headers=demo["hr"]).json()["reasons"]


# ======================================================================================================================
# 8. Strategic and Human-Centric Roles
# ======================================================================================================================
def strategic(client, demo, kind: str, title: str, **details) -> dict:
    res = client.post(f"{STRAT}/items", headers=demo["hr"], json={"kind": kind, "title": title, "due_date": (date.today() + timedelta(days=30)).isoformat(),
                                                                  "details": details})
    assert res.status_code == 201, res.text
    item = res.json()
    assert item["owner"] and item["status"]
    assert item["id"] in [x["id"] for x in items(client.get(f"{STRAT}/items", headers=demo["hr"], params={"kind": kind}).json())]
    return item


def test_8_01_stakeholder_coordination(client, demo):
    """8.1 Stakeholder coordination (manual): stakeholder register with owner, status and due date."""
    strategic(client, demo, "stakeholder", "Finance head: payroll calendar")


def test_8_02_strategic_planning(client, demo):
    """8.2 Strategic planning (manual): register of strategic plans."""
    strategic(client, demo, "plan", "Hiring plan 2027")


def test_8_03_vendor_coordination(client, demo):
    """8.3 Vendor coordination (manual): uses the vendor screens of Recruitment (1.3)."""
    assert items(client.get(f"{REC}/vendors", headers=demo["hr"]).json())
    assert client.get(f"{REC}/vendors", headers=demo["manager"]).status_code == 200


def test_8_04_panel_coordination(client, demo, sample):
    """8.4 Panel coordination (manual): uses the interview panel screens of Recruitment (1.6)."""
    panel = items(client.get(f"{REC}/jobs/{job(sample, 'JOB-0001').id}/panel", headers=demo["manager"]).json())
    assert panel and all(p["user"]["full_name"] for p in panel)


def test_8_05_human_decision_making(client, demo, sample):
    """8.5 Human intervention-based decision making (manual): register of decisions; every AI result waits for a person."""
    strategic(client, demo, "decision", "Hybrid work policy", decision="3 office days a week")
    python_job = job(sample, "JOB-0001")
    stages = {a.id: a.stage for a in sample.scalars(select(Application).where(Application.job_id == python_job.id))}
    client.post(f"{REC}/jobs/{python_job.id}/screen", headers=demo["hr"])
    sample.expire_all()
    assert {a.id: a.stage for a in sample.scalars(select(Application).where(Application.job_id == python_job.id))} == stages  # scores only
    train(client, demo, "attrition")
    sample.expire_all()
    assert sample.scalar(select(func.count()).select_from(Employee).where(Employee.status == "notice")) == \
        len(sample.scalars(select(ExitCase).where(ExitCase.status == "notice")).all())  # a risk score changes nobody's status


def test_8_06_employee_retention_strategy(client, demo):
    """8.6 Employee retention strategy (manual): register of retention strategies."""
    strategic(client, demo, "retention_strategy", "Career paths for senior engineers")


def test_8_07_conflict_management(client, demo):
    """8.7 Conflict management (manual): register of conflict management."""
    strategic(client, demo, "conflict", "Shift allocation disputes in operations")
