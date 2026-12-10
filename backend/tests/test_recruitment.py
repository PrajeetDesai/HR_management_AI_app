"""Recruitment: parsing, scoring, scheduling clashes, approvals (requisition + offer), permissions, AI fallbacks."""
from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.permissions import Role
from app.models import Application, Candidate, Job, Offer
from app.services import notifications
from app.services.recruitment import calendars, ics, parsing, scoring, texts
from tests.conftest import login, make_user

R = "/api/v1/recruitment"
SKILLS = [("Python", ["python3"]), ("Django", []), ("SQL", ["postgresql", "mysql"]), ("Docker", []), ("REST APIs", ["rest api"]),
          ("Go", ["golang"]), ("C++", []), ("Java", []), ("JavaScript", ["js"]), ("Excel", [])]

RESUME = """Ananya Iyer
Backend Developer at Persistent Systems
Location: Pune | ananya.iyer@example.com | +91 98765 43210
Summary: 5 years of experience building Python and Django services on PostgreSQL. Comfortable with Docker and REST API design.
Education: M.Tech, College of Engineering Pune 2015 - 2017
Notice period: 30 days
Expected CTC: 24 LPA
"""


def make_pdf(text: str) -> bytes:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=11)
    for line in text.splitlines():
        pdf.multi_cell(0, 6, line or " ", new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def make_docx(text: str) -> bytes:
    import docx

    d = docx.Document()
    for line in text.splitlines():
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


@pytest.fixture
def outbox(monkeypatch):
    """Capture emails instead of sending them (they dispatch after commit)."""
    sent: list[notifications.Email] = []

    class Immediate:
        def submit(self, fn, email):
            sent.append(email)

    monkeypatch.setattr(notifications, "_email_pool", Immediate())
    return sent


@pytest.fixture
def team(db, client):
    hr = make_user(db, Role.HR)
    manager = make_user(db, Role.MANAGER)
    admin = make_user(db, Role.ADMIN)
    employee = make_user(db, Role.EMPLOYEE)
    return {"hr": (hr, login(client, hr.email)), "manager": (manager, login(client, manager.email)),
            "admin": (admin, login(client, admin.email)), "employee": (employee, login(client, employee.email))}


def open_job(db, hiring_manager_id=None, **kw) -> Job:
    job = Job(code=kw.pop("code", "JOB-0100"), title=kw.pop("title", "Senior Python Developer"), location="Pune", experience_min=4,
              experience_max=8, salary_min=1_800_000, salary_max=2_600_000, skills_required=["Python", "Django", "SQL", "Docker"],
              skills_preferred=["AWS"], description="Build Django REST APIs on PostgreSQL with Docker.", status="open",
              hiring_manager_id=hiring_manager_id, **kw)
    db.add(job)
    db.commit()
    return job


def candidate(db, name="Asha Rao", email="asha@example.com", **kw) -> Candidate:
    c = Candidate(full_name=name, email=email, phone=kw.pop("phone", None), location=kw.pop("location", "Pune"),
                  total_experience=kw.pop("total_experience", 5), skills=kw.pop("skills", ["Python", "Django", "SQL", "Docker"]),
                  resume_text=kw.pop("resume_text", "Python Django SQL Docker REST APIs developer"), **kw)
    db.add(c)
    db.commit()
    return c


# ---- Parsing ----------------------------------------------------------------
def test_pdf_and_docx_resumes_parse_to_the_same_fields():
    for name, data in (("ananya.pdf", make_pdf(RESUME)), ("ananya.docx", make_docx(RESUME))):
        p = parsing.parse_resume(parsing.extract_text(name, data), SKILLS, filename=name)
        assert p.full_name == "Ananya Iyer"
        assert p.email == "ananya.iyer@example.com" and p.phone == "9876543210"
        assert p.location == "Pune" and p.total_experience == 5
        assert set(p.skills) == {"Python", "Django", "SQL", "Docker", "REST APIs"}
        assert "M.Tech / M.E." in p.education
        assert p.notice_period_days == 30 and p.expected_salary == 2_400_000
        assert p.current_title == "Backend Developer" and p.current_company == "Persistent Systems"


def test_skill_matching_respects_word_boundaries():
    text = "I go to work. JavaScript and C++ developer. Golang hobbyist."
    found = parsing.find_skills(text, SKILLS)
    assert "C++" in found and "JavaScript" in found and "Go" in found  # via the 'golang' alias
    assert "Java" not in found  # not fooled by 'JavaScript'
    assert "Go" not in parsing.find_skills("I go to the gym", SKILLS)


def test_experience_from_date_ranges_ignores_education():
    text = "Infosys Jan 2019 - Dec 2020\nTCS Jun 2016 - Dec 2018\nB.Tech, VIT University 2012 - 2016"
    assert parsing.experience_from_text(text) == 4.6  # 24 + 31 months; education years ignored


def test_helpers_normalise_values():
    assert parsing.normalize_phone("+91 98765-43210") == "9876543210"
    assert parsing.parse_salary("12.5 lakhs") == 1_250_000 and parsing.parse_salary("1.2 Cr") == 12_000_000
    assert parsing.parse_experience("5 years 6 months") == 5.5
    assert parsing.parse_notice("Immediate") == 0 and parsing.parse_notice("2 months") == 60


def test_candidate_search_matches_text_and_phone_numbers(client, db, team):
    _, hr = team["hr"]
    candidate(db, name="Ravi Nair", email="ravi2@example.com", phone="9822012345", skills=["Kotlin"])
    candidate(db, name="Meena Das", email="meena@example.com", phone="9900022222", skills=["Python"])
    names = lambda q: sorted(c["full_name"] for c in client.get(f"{R}/candidates", headers=hr, params={"q": q}).json()["items"])  # noqa: E731
    assert names("ravi2@example.com") == ["Ravi Nair"]  # the "2" in an email must not match every phone number
    assert names("98220") == ["Ravi Nair"]  # phone-like queries search phones
    assert names("kotlin") == ["Ravi Nair"]  # skills are searchable
    assert names("das") == ["Meena Das"]


def test_portal_csv_and_xlsx_import_deduplicates(client, db, team):
    _, hr = team["hr"]
    candidate(db, name="Existing Person", email="dup@example.com")
    csv_data = ("Candidate Name,Email ID,Mobile No,Current Location,Total Experience,Key Skills,Expected CTC\n"
                "Ravi Kumar,ravi@example.com,+91 9876500001,Bangalore,4 years,\"Python, Django\",18 LPA\n"
                "Ravi K,RAVI@example.com,,Bengaluru,4,Python,\n"           # same email -> merged in batch
                "Old Friend,dup@example.com,,Pune,6,SQL,\n"               # existing candidate -> merged
                "No Contact,,,Pune,3,Excel,\n").encode()                 # no email/phone -> error
    res = client.post(f"{R}/candidates/import", headers=hr, data={"source_detail": "Naukri"},
                      files={"file": ("naukri.csv", io.BytesIO(csv_data), "text/csv")})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["created"] == 1 and body["merged"] == 2 and len(body["failed"]) == 1
    ravi = db.scalar(select(Candidate).where(Candidate.email == "ravi@example.com"))
    assert ravi.location == "Bengaluru" and ravi.expected_salary == 1_800_000 and ravi.total_experience == 4

    from openpyxl import Workbook

    wb = Workbook()
    wb.active.append(["Name", "Email", "Phone", "Experience", "Skills"])
    wb.active.append(["Meera Shah", "meera@example.com", "9876500002", "3.5", "Excel; Payroll"])
    buf = io.BytesIO()
    wb.save(buf)
    res = client.post(f"{R}/candidates/import", headers=hr,
                      files={"file": ("export.xlsx", io.BytesIO(buf.getvalue()), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert res.status_code == 200 and res.json()["created"] == 1


def test_bulk_resume_upload_parses_dedupes_and_rejects_bad_files(client, db, team):
    _, hr = team["hr"]
    job = open_job(db)
    files = [("files", ("ananya.pdf", io.BytesIO(make_pdf(RESUME)), "application/pdf")),
             ("files", ("ananya-copy.docx", io.BytesIO(make_docx(RESUME)), "application/octet-stream")),
             ("files", ("virus.pdf", io.BytesIO(b"MZ\x90 not a pdf"), "application/pdf"))]
    res = client.post(f"{R}/candidates/upload-resumes", headers=hr, data={"job_id": str(job.id)}, files=files)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["created"] == 1 and body["merged"] == 1 and body["added_to_job"] == 1
    assert body["failed"][0]["file"] == "virus.pdf"
    cid = body["candidate_ids"][0]
    docs = client.get(f"{R}/candidates/{cid}/documents", headers=hr).json()
    assert len(docs) == 2 and {d["category"] for d in docs} == {"resume"}
    app = db.scalar(select(Application).where(Application.candidate_id == cid))
    assert app.stage == "applied" and app.score is not None  # scored, but never auto-moved


# ---- Scoring ----------------------------------------------------------------
def test_scoring_ranks_and_explains(db):
    job = open_job(db)
    strong = candidate(db, "Strong Fit", "s@example.com", total_experience=6)
    weak = candidate(db, "Weak Fit", "w@example.com", total_experience=1, location="Delhi", skills=["Excel"],
                     resume_text="Excel reports and data entry")
    results = scoring.score_candidates(job, [strong, weak], SKILLS)
    assert results[strong.id].score > results[weak.id].score + 30
    reasons = " | ".join(results[weak.id].details["reasons"])
    assert "missing: Python, Django, SQL, Docker" in reasons
    assert "below the 4 yrs minimum" in reasons and "job is in Pune" in reasons
    assert results[strong.id].details["must_have"]["coverage"] == 1.0


def test_matching_candidates_and_benchmark(client, db, team):
    _, hr = team["hr"]
    job = open_job(db)
    a = candidate(db, "Alpha", "a@example.com", expected_salary=2_000_000)
    b = candidate(db, "Beta", "b@example.com", skills=["Python"], expected_salary=3_000_000)
    matches = client.get(f"{R}/jobs/{job.id}/matches", headers=hr).json()
    assert [m["candidate"]["full_name"] for m in matches][:2] == ["Alpha", "Beta"]
    added = client.post(f"{R}/jobs/{job.id}/applications", headers=hr, json={"candidate_ids": [a.id, b.id]}).json()
    ids = ",".join(str(x["id"]) for x in added)
    bench = client.get(f"{R}/jobs/{job.id}/benchmark", headers=hr, params={"ids": ids}).json()
    alpha, beta = bench["candidates"]
    assert alpha["name"] == "Alpha" and alpha["budget"]["within"] is True
    assert beta["budget"]["within"] is False and "Django" in beta["skills_missing"]
    assert client.get(f"{R}/jobs/{job.id}/benchmark", headers=hr, params={"ids": str(added[0]["id"])}).status_code == 400


# ---- Scheduling ----------------------------------------------------------------
def _slot(days=2, hour=5):
    base = (datetime.now(timezone.utc) + timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0)
    return base


def test_interview_clashes_are_blocked_and_invites_have_ics(client, db, team, outbox):
    hr_user, hr = team["hr"]
    mgr, _ = team["manager"]
    job = open_job(db)
    c1, c2 = candidate(db, "One", "one@example.com"), candidate(db, "Two", "two@example.com")
    apps = client.post(f"{R}/jobs/{job.id}/applications", headers=hr, json={"candidate_ids": [c1.id, c2.id]}).json()
    start = _slot()
    payload = {"application_id": apps[0]["id"], "round_name": "Technical 1", "starts_at": start.isoformat(),
               "duration_minutes": 60, "panel_user_ids": [mgr.id], "mode": "video", "location": "https://meet.example.com/x"}
    first = client.post(f"{R}/interviews", headers=hr, json=payload)
    assert first.status_code == 201, first.text
    assert db.get(Application, apps[0]["id"]).stage == "interview"  # scheduling moves Applied -> Interview

    invite = outbox[-1]
    assert invite.to == "one@example.com" and mgr.email in invite.cc
    ics_att = invite.attachments[0]
    assert ics_att.filename == "interview.ics" and b"METHOD:REQUEST" in ics_att.data and b"BEGIN:VEVENT" in ics_att.data

    # Same panelist, overlapping 30 minutes -> clash for the other candidate
    clash = {**payload, "application_id": apps[1]["id"], "starts_at": (start + timedelta(minutes=30)).isoformat()}
    check = client.post(f"{R}/interviews/check", headers=hr, json={k: clash[k] for k in ("application_id", "starts_at", "duration_minutes", "panel_user_ids")}).json()
    assert len(check["clashes"]) == 1 and mgr.full_name in check["clashes"][0]["who"]
    assert client.post(f"{R}/interviews", headers=hr, json=clash).status_code == 409
    # Back-to-back (starts when the first ends) is fine
    ok = {**clash, "starts_at": (start + timedelta(minutes=60)).isoformat()}
    assert client.post(f"{R}/interviews", headers=hr, json=ok).status_code == 201
    # Same candidate with a different panel also clashes
    same_cand = {**payload, "panel_user_ids": [hr_user.id], "starts_at": (start + timedelta(minutes=15)).isoformat()}
    assert client.post(f"{R}/interviews", headers=hr, json=same_cand).status_code == 409


def test_suggested_slots_avoid_busy_times(client, db, team):
    _, hr = team["hr"]
    mgr, _ = team["manager"]
    job = open_job(db)
    c = candidate(db)
    app = client.post(f"{R}/jobs/{job.id}/applications", headers=hr, json={"candidate_ids": [c.id]}).json()[0]
    slots = client.get(f"{R}/interviews/suggest", headers=hr, params={"application_id": app["id"], "panel": str(mgr.id)}).json()["slots"]
    assert len(slots) == 6
    first = datetime.fromisoformat(slots[0]["starts_at"])
    client.post(f"{R}/interviews", headers=hr, json={"application_id": app["id"], "starts_at": first.isoformat(),
                                                      "panel_user_ids": [mgr.id], "send_invite": False})
    again = client.get(f"{R}/interviews/suggest", headers=hr, params={"application_id": app["id"], "panel": str(mgr.id)}).json()["slots"]
    assert slots[0]["starts_at"] not in [s["starts_at"] for s in again]
    from zoneinfo import ZoneInfo
    assert all(datetime.fromisoformat(s["starts_at"]).astimezone(ZoneInfo("Asia/Kolkata")).weekday() < 5 for s in again)


def test_ics_lines_are_escaped_and_folded():
    start = datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)
    text = ics.build_invite(uid="u1@hrms", sequence=2, start=start, end=start + timedelta(hours=1), summary="Interview; Round, 1",
                            description="Line one\nLine two " + "x" * 120, location="Room 2", organizer_email="hr@example.com",
                            organizer_name="HR", attendees=[("Asha", "asha@example.com")])
    assert "DTSTART:20261201T050000Z" in text and "SEQUENCE:2" in text
    assert r"SUMMARY:Interview\; Round\, 1" in text and r"Line one\nLine two" in text
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))


def test_feedback_only_from_panel_or_hr(client, db, team):
    _, hr = team["hr"]
    mgr, mgr_h = team["manager"]
    other_mgr = make_user(db, Role.MANAGER)
    job = open_job(db)
    c = candidate(db)
    app = client.post(f"{R}/jobs/{job.id}/applications", headers=hr, json={"candidate_ids": [c.id]}).json()[0]
    iv = client.post(f"{R}/interviews", headers=hr, json={"application_id": app["id"], "starts_at": _slot().isoformat(),
                                                          "panel_user_ids": [mgr.id], "send_invite": False}).json()
    fb = {"ratings": {"technical": 4, "communication": 5}, "recommendation": "yes", "comments": "Good"}
    assert client.post(f"{R}/interviews/{iv['id']}/feedback", headers=login(client, other_mgr.email), json=fb).status_code == 403
    res = client.post(f"{R}/interviews/{iv['id']}/feedback", headers=mgr_h, json=fb)
    assert res.status_code == 201 and res.json()["overall"] == 4.5
    bad = {**fb, "ratings": {"technical": 9}}
    assert client.post(f"{R}/interviews/{iv['id']}/feedback", headers=mgr_h, json=bad).status_code == 422


# ---- Approvals ------------------------------------------------------------------
def test_requisition_approval_opens_the_job(client, db, team):
    mgr, mgr_h = team["manager"]
    _, hr = team["hr"]
    _, admin = team["admin"]
    job = client.post(f"{R}/jobs", headers=mgr_h, json={"title": "Data Analyst", "location": "Pune", "experience_min": 2,
                                                        "skills_required": ["SQL", "Excel"], "description": "Analyse data."}).json()
    assert job["status"] == "draft" and job["hiring_manager"]["id"] == mgr.id  # manager becomes hiring manager
    assert client.post(f"{R}/jobs/{job['id']}/applications", headers=hr, json={"candidate_ids": [candidate(db).id]}).status_code == 400
    sub = client.post(f"{R}/jobs/{job['id']}/submit", headers=mgr_h).json()
    assert sub["status"] == "pending_approval"
    assert client.patch(f"{R}/jobs/{job['id']}", headers=mgr_h, json={"title": "Changed"}).status_code == 400  # locked
    req_id = sub["approval_request_id"]
    assert client.post(f"{f'/api/v1/approvals/{req_id}'}/approve", headers=hr, json={}).status_code == 200
    assert client.get(f"{R}/jobs/{job['id']}", headers=hr).json()["status"] == "pending_approval"  # admin step left
    assert client.post(f"/api/v1/approvals/{req_id}/approve", headers=admin, json={}).status_code == 200
    assert client.get(f"{R}/jobs/{job['id']}", headers=hr).json()["status"] == "open"


def test_requisition_rejection_and_withdrawal(client, db, team):
    _, mgr_h = team["manager"]
    _, hr = team["hr"]
    jid = client.post(f"{R}/jobs", headers=mgr_h, json={"title": "QA Engineer", "description": "Test things."}).json()["id"]
    req = client.post(f"{R}/jobs/{jid}/submit", headers=mgr_h).json()["approval_request_id"]
    client.post(f"/api/v1/approvals/{req}/reject", headers=hr, json={"comment": "No budget"})
    assert client.get(f"{R}/jobs/{jid}", headers=hr).json()["status"] == "rejected"
    client.patch(f"{R}/jobs/{jid}", headers=mgr_h, json={"openings": 2})  # editable again
    client.post(f"{R}/jobs/{jid}/submit", headers=mgr_h)
    assert client.post(f"{R}/jobs/{jid}/withdraw", headers=mgr_h).json()["status"] == "draft"


def test_offer_approval_release_and_joined_rule(client, db, team, outbox):
    mgr, mgr_h = team["manager"]
    _, hr = team["hr"]
    _, admin = team["admin"]
    job = open_job(db, hiring_manager_id=mgr.id)
    c = candidate(db)
    app = client.post(f"{R}/jobs/{job.id}/applications", headers=hr, json={"candidate_ids": [c.id]}).json()[0]
    offer = client.post(f"{R}/applications/{app['id']}/offers", headers=hr,
                        json={"designation": "Senior Python Developer", "annual_ctc": 2_400_000,
                              "joining_date": "2027-01-15", "expires_on": "2026-12-20"}).json()
    assert offer["status"] == "draft" and "{candidate_first_name}" in offer["body"]
    assert db.get(Application, app["id"]).stage == "offer"
    assert client.post(f"{R}/offers/{offer['id']}/send", headers=hr, json={}).status_code == 400  # not approved yet
    assert client.post(f"{R}/applications/{app['id']}/move", headers=hr, json={"stage": "joined"}).status_code == 400

    sub = client.post(f"{R}/offers/{offer['id']}/submit", headers=hr).json()
    assert sub["status"] == "pending_approval" and sub["document"]["category"] == "offer_letter"
    assert client.patch(f"{R}/offers/{offer['id']}", headers=hr, json={"annual_ctc": 9}).status_code == 400  # locked
    req = sub["approval_request_id"]
    steps = client.get(f"/api/v1/approvals/{req}", headers=hr).json()["steps"]
    assert steps[0]["approver_user_id"] == mgr.id  # hiring manager from approver_context
    client.post(f"/api/v1/approvals/{req}/approve", headers=mgr_h, json={})
    client.post(f"/api/v1/approvals/{req}/approve", headers=admin, json={})
    assert db.get(Offer, offer["id"]).status == "approved"

    sent = client.post(f"{R}/offers/{offer['id']}/send", headers=hr, json={})
    assert sent.status_code == 200 and sent.json()["status"] == "sent"
    email = outbox[-1]
    assert email.to == c.email and email.attachments[0].mime == "application/pdf"
    assert email.attachments[0].data.startswith(b"%PDF")

    assert client.post(f"{R}/offers/{offer['id']}/respond", headers=hr, json={"decision": "accepted"}).json()["status"] == "accepted"
    joined = client.post(f"{R}/applications/{app['id']}/move", headers=hr, json={"stage": "joined"})
    assert joined.status_code == 200 and joined.json()["stage"] == "joined"
    assert client.post(f"{R}/applications/{app['id']}/move", headers=hr, json={"stage": "offer"}).status_code == 400  # final
    stages = [(h["from_stage"], h["to_stage"]) for h in joined.json()["history"]]
    assert stages[0] == (None, "applied") and stages[-1] == ("offer", "joined")


# ---- Permissions -----------------------------------------------------------------
def test_employee_has_no_recruitment_access(client, team):
    _, emp = team["employee"]
    for path in ("/jobs", "/candidates", "/vendors", "/pipeline", "/summary"):
        assert client.get(R + path, headers=emp).status_code == 403


def _recruitment_routes(client):
    """Every recruitment endpoint, from the OpenAPI schema: (method, path, url with ids filled in)."""
    import re

    for path, ops in client.app.openapi()["paths"].items():
        if path.startswith(R):
            for method in sorted(ops):
                yield method.upper(), path, re.sub(r"\{[^}]+\}", "1", path)


def test_every_recruitment_route_checks_the_recruitment_permission(client, team):
    """Walk every registered recruitment endpoint: an employee is refused everywhere,
    while HR (full recruitment access) is never refused - so the check is real."""
    _, emp = team["employee"]
    _, hr = team["hr"]
    routes = list(_recruitment_routes(client))
    assert len(routes) > 60, "recruitment routes not found"
    for method, path, url in routes:
        res = client.request(method, url, headers=emp, json={})
        assert res.status_code == 403, f"{method} {path} -> {res.status_code} for an employee"
    for method, path, url in routes:
        if method == "DELETE":
            continue  # don't delete fixtures mid-sweep; DELETE is covered by the employee check above
        res = client.request(method, url, headers=hr, json={})
        assert res.status_code != 403, f"{method} {path} refused for HR: {res.text}"


def test_manager_permissions_follow_the_role_matrix(client, db, team):
    """Managers have recruitment view/create/approve but not update/delete/export."""
    _, mgr = team["manager"]
    job = open_job(db)
    c = candidate(db)
    assert client.get(f"{R}/jobs/{job.id}/applications", headers=mgr).status_code == 200
    assert client.post(f"{R}/jobs", headers=mgr, json={"title": "Site Engineer"}).status_code == 201
    assert client.post(f"{R}/jobs/{job.id}/screen", headers=mgr).status_code == 403
    assert client.patch(f"{R}/candidates/{c.id}", headers=mgr, json={"location": "Delhi"}).status_code == 403
    assert client.delete(f"{R}/candidates/{c.id}", headers=mgr).status_code == 403
    assert client.post(f"{R}/skills", headers=mgr, json={"name": "Kotlin"}).status_code == 403
    assert client.put(f"{R}/offer-template", headers=mgr, json={"body": "x" * 40}).status_code == 403


def test_manager_can_view_but_not_move_and_sees_masked_contacts(client, db, team):
    _, mgr_h = team["manager"]
    _, hr = team["hr"]
    job = open_job(db)
    c = candidate(db, phone="9876543210", expected_salary=2_000_000)
    app = client.post(f"{R}/jobs/{job.id}/applications", headers=hr, json={"candidate_ids": [c.id]}).json()[0]
    seen = client.get(f"{R}/candidates/{c.id}", headers=mgr_h).json()
    assert seen["masked"] and seen["email"] == "a***@example.com" and seen["phone"] == "XXXXXX3210" and seen["expected_salary"] is None
    assert client.get(f"{R}/candidates/{c.id}", headers=hr).json()["email"] == "asha@example.com"
    assert client.post(f"{R}/applications/{app['id']}/move", headers=mgr_h, json={"stage": "screened"}).status_code == 403
    assert client.get(f"{R}/candidates/export", headers=mgr_h).status_code == 403
    assert client.post(f"{R}/applications/{app['id']}/move", headers=hr, json={"stage": "screened"}).status_code == 200


def test_rejection_is_recorded_with_reason_and_can_reopen(client, db, team):
    _, hr = team["hr"]
    job = open_job(db)
    app = client.post(f"{R}/jobs/{job.id}/applications", headers=hr, json={"candidate_ids": [candidate(db).id]}).json()[0]
    rej = client.post(f"{R}/applications/{app['id']}/move", headers=hr, json={"stage": "rejected", "reason": "Salary too high"}).json()
    assert rej["stage"] == "rejected" and rej["rejection_reason"] == "Salary too high"
    back = client.post(f"{R}/applications/{app['id']}/move", headers=hr, json={"stage": "screened"}).json()
    assert back["stage"] == "screened" and back["rejection_reason"] is None


# ---- AI with template fallback -------------------------------------------------------
def test_jd_and_emails_fall_back_to_templates_when_ai_disabled(client, db, team, outbox):
    _, hr = team["hr"]
    jd = client.post(f"{R}/jd/generate", headers=hr, json={"title": "Payroll Executive", "location": "Mumbai",
                                                           "experience_min": 2, "skills": ["Payroll Processing", "TDS"]}).json()
    assert jd["source"] == "template" and "Payroll Executive" in jd["text"] and "Hands-on experience with TDS" in jd["text"]
    job = open_job(db)
    app = client.post(f"{R}/jobs/{job.id}/applications", headers=hr, json={"candidate_ids": [candidate(db).id]}).json()[0]
    draft = client.post(f"{R}/applications/{app['id']}/draft-email", headers=hr, json={"kind": "rejection"}).json()
    assert draft["source"] == "template" and draft["body"].startswith("Dear Asha,") and "{" not in draft["body"]
    sent = client.post(f"{R}/applications/{app['id']}/send-email", headers=hr,
                       json={"kind": "rejection", "subject": draft["subject"], "body": draft["body"] + "\nEdited by HR"})
    assert sent.status_code == 201 and outbox[-1].to == "asha@example.com" and "Edited by HR" in outbox[-1].text
    assert client.get(f"{R}/candidates/{app['candidate']['id']}/communications", headers=hr).json()[0]["kind"] == "rejection"


def test_ai_drafts_never_include_candidate_personal_data(monkeypatch):
    prompts = []

    def fake_llm(prompt, system=None, max_tokens=None):
        prompts.append(prompt)
        return "Subject: Next steps for {job_title}\n\nDear {candidate_first_name},\nGreat news from {company}.\n{sender_name}"

    monkeypatch.setattr("app.services.llm.generate_text", fake_llm)
    subject, body, source = texts.draft_email("status_update", {"candidate_first_name": "Asha", "candidate_name": "Asha Rao",
                                                                "job_title": "Analyst", "company": "ACME", "sender_name": "Sunita",
                                                                "stage_label": "Interview"})
    assert source == "ai" and subject == "Next steps for Analyst" and body.startswith("Dear Asha,")
    assert "Asha" not in prompts[0]


def test_the_email_template_comes_at_once_without_asking_the_ai(client, db, team, monkeypatch):
    """The email dialog opens with the template; a local AI model can take minutes, so it is asked only on request."""
    asked = []
    monkeypatch.setattr("app.services.llm.generate_text", lambda prompt, system=None, max_tokens=None: asked.append(prompt) or
                        "Subject: Hello from {company}\n\nDear {candidate_first_name},\nThanks.\n{sender_name}")
    _, hr = team["hr"]
    app = client.post(f"{R}/jobs/{open_job(db).id}/applications", headers=hr, json={"candidate_ids": [candidate(db).id]}).json()[0]
    url = f"{R}/applications/{app['id']}/draft-email"
    quick = client.post(url, headers=hr, json={"kind": "status_update", "use_ai": False}).json()
    assert quick["source"] == "template" and quick["body"].startswith("Dear Asha,") and asked == []
    ai = client.post(url, headers=hr, json={"kind": "status_update"}).json()  # use_ai defaults to true
    assert ai["source"] == "ai" and ai["body"].startswith("Dear Asha,") and len(asked) == 1

    # A draft with a gap of the model's own ({date}) is not used: the complete template comes instead
    monkeypatch.setattr("app.services.llm.generate_text", lambda prompt, system=None, max_tokens=None:
                        "Subject: Interview\n\nDear {candidate_first_name},\nSee you on {date}.\n{sender_name}")
    gap = client.post(url, headers=hr, json={"kind": "status_update"}).json()
    assert gap["source"] == "template" and "{" not in gap["body"] + gap["subject"]

    # Names the model makes up in the greeting or sign-off are replaced by the real ones
    monkeypatch.setattr("app.services.llm.generate_text", lambda prompt, system=None, max_tokens=None:
                        "Subject: Re: Your application\n\nDear Rohan,\n\nYou are through to the next round.\n\nKind regards,\nAmit Jain\nSome Co")
    named = client.post(url, headers=hr, json={"kind": "status_update"}).json()
    assert named["source"] == "ai" and named["subject"] == "Your application"
    assert named["body"].startswith("Dear Asha,\n\nYou are through to the next round.\n\nKind regards,\n")
    assert "Rohan" not in named["body"] and "Amit" not in named["body"] and "Some Co" not in named["body"]


def test_external_calendars_are_optional(monkeypatch):
    import httpx

    assert calendars.status() == {"google": False, "microsoft": False}
    assert calendars.external_busy(["a@example.com"], datetime.now(timezone.utc), datetime.now(timezone.utc))["checked"] == []

    from app.core.config import settings
    for k, v in {"ms_tenant_id": "t", "ms_client_id": "c", "ms_client_secret": "s", "ms_organizer_email": "hr@example.com"}.items():
        monkeypatch.setattr(settings, k, v)

    def handler(request: httpx.Request) -> httpx.Response:
        if "oauth2" in str(request.url):
            return httpx.Response(200, json={"access_token": "tok"})
        return httpx.Response(200, json={"value": [{"scheduleId": "a@example.com", "scheduleItems": [
            {"status": "busy", "start": {"dateTime": "2026-12-01T05:00:00"}, "end": {"dateTime": "2026-12-01T06:00:00"}}]}]})

    start = datetime(2026, 12, 1, 5, 30, tzinfo=timezone.utc)
    res = calendars.external_busy(["a@example.com"], start, start + timedelta(hours=1), client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert res["checked"] == ["microsoft"]
    assert len(calendars.clashes_from_busy(res["busy"], start, start + timedelta(hours=1))) == 1

    broken = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    assert calendars.external_busy(["a@example.com"], start, start, client=broken)["warnings"]  # never raises
