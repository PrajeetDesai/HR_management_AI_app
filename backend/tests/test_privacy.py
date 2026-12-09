"""DPDP: consent, access and erasure over every module, on the full sample data."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from app.core.config import settings
from app.core.permissions import Role
from app.db.base import Base
from app.models import AuditLog, Employee, User
from app.models.analytics import AnalyticsModel, AttritionScore
from app.models.approval import ApprovalRequest
from app.models.exits import ExitCase
from app.models.misc import ConsentRecord, EmployeeDocument, Notification
from app.models.onboarding import Onboarding
from app.models.payroll import AttendanceDay, Claim, LeaveRequest, PayProfile, Payslip
from app.models.recruitment import Application, Candidate, CandidateDocument, Interview, Offer
from app.models.relations import Appraisal, CaseNote, ERCase, Feedback, Grievance, SurveyResponse
from app.services import documents, privacy
from app.services.relations import private_key
from scripts.seed import DEMO_PASSWORD
from tests.conftest import login, make_employee, make_user
from tests.routes import V1

P = f"{V1}/privacy"
PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def hr_headers(client, sample):
    return login(client, sample.scalar(select(User).where(User.role == Role.HR)).email, DEMO_PASSWORD)


# ---- Coverage --------------------------------------------------------------------------------
NOT_PERSONAL = {  # settings, lists and records about the organisation
    "departments", "designations", "sites", "projects", "role_permissions", "approval_workflows", "approval_workflow_steps",
    "pay_leave_types", "pay_holidays", "pay_shifts", "pay_challans", "pay_kms_rates", "rec_vendors", "rec_vendor_contacts", "rec_skills",
    "rec_offer_templates", "wf_headcount_plans", "wf_skill_requirements", "er_survey_questions", "er_kpis", "er_grievance_examples",
    "ex_contractors", "an_alerts",
}


def test_every_table_is_classified():
    tables = {t.name: {fk.column.table.name for c in t.columns for fk in c.foreign_keys} for t in Base.metadata.sorted_tables}
    covered = set(privacy.TABLES) | privacy.WORK_RECORDS
    people = {"employees", "users", "onb_joiners", "rec_candidates", "rec_applications", "ex_cases"}
    missing = {name for name, links in tables.items() if links & people and name not in covered}
    assert not missing, f"linked to people but not in privacy.TABLES / WORK_RECORDS: {missing}"
    unknown = set(tables) - covered - NOT_PERSONAL
    assert not unknown, f"classify these tables in privacy.TABLES or NOT_PERSONAL: {unknown}"
    assert covered <= set(tables), covered - set(tables)


# ---- The person used in the tests: someone with data in every module ---------------------------
@pytest.fixture
def person(sample):
    """An employee who was hired through the app, worked, got reviewed and left."""
    case = sample.scalars(select(ExitCase).order_by(ExitCase.id)).unique().all()
    case = max(case, key=lambda c: (c.settlement is not None, len(c.letters), len(c.kt_items)))
    e = sample.get(Employee, case.employee_id)
    user = sample.scalar(select(User).where(User.employee_id == e.id)) or make_user(sample, Role.EMPLOYEE, employee=e)
    e.phone, e.address, e.aadhaar_number, e.pan_number = "+91 9812345670", "12 Lake View Road", "234123412346", "QWEPS1234K"
    e.bank_account_number, e.bank_ifsc = "998877665544", "HDFC0001234"
    cand = Candidate(full_name=e.full_name, email="personal.mail@example.com", phone="9812345670", source="Other", skills=["python"],
                     resume_text=f"{e.full_name} 9812345670", expected_salary=2_913_571, current_company="Prior Ltd", location="Old Town")
    sample.add(cand)
    sample.flush()
    job_id = sample.scalar(text("SELECT id FROM rec_jobs ORDER BY id"))
    app = Application(candidate_id=cand.id, job_id=job_id, stage="joined", score_details={"why": e.full_name})
    sample.add(app)
    sample.flush()
    offer = Offer(application_id=app.id, designation="Engineer", joining_date=e.joining_date, expires_on=e.joining_date, annual_ctc=2_913_571, body=f"Dear {e.full_name}", status="accepted")
    sample.add(offer)
    sample.add(Onboarding(full_name=e.full_name, email="personal.mail@example.com", phone="9812345670", designation="Engineer", aadhaar_number="234123412346",
                          pan_number="QWEPS1234K", annual_ctc="2913571", joining_date=e.joining_date, employee_id=e.id, candidate_id=cand.id,
                          status="joined"))
    for i, (model, owner) in enumerate(((EmployeeDocument, {"employee_id": e.id, "category": "id_proof"}),
                                        (CandidateDocument, {"candidate_id": cand.id, "category": "resume"}))):
        path = Path(settings.upload_dir) / f"{i:032x}.pdf"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(PDF)
        sample.add(model(original_filename=f"{e.full_name}.pdf", stored_filename=path.name, content_type="application/pdf", size_bytes=len(PDF),
                         sha256="0" * 64, **owner))
    sample.add(Feedback(employee_id=e.id, giver_id=user.id, kind="praise", text=f"{e.full_name} helped a lot", shared=True))
    hr = sample.scalar(select(User).where(User.role == Role.HR))
    sample.add(Feedback(employee_id=e.id, giver_id=hr.id, kind="general", text="A confidential remark", shared=False))
    sample.add(Grievance(reference="GRV-9001", employee_id=e.id, reporter_key=private_key("grievance", user.id), anonymous=False, subject="Named matter",
                         description=f"I, {e.full_name}, report", category="other", priority="low", classified_by="hr"))
    sample.add(Grievance(reference="GRV-9002", reporter_key=private_key("grievance", user.id), anonymous=True, subject="Unnamed matter",
                         description="Nobody may know who wrote this", category="other", priority="low", classified_by="hr"))
    both = ERCase(kind="issue", title=f"About {e.full_name}", description=f"{e.full_name} and a colleague",
                  employee_ids=[e.id, hr.employee_id or 1], status="open")
    both.notes.append(CaseNote(body=f"Spoke with {e.full_name}"))
    sample.add(both)
    sample.add(Notification(user_id=hr.id, title=f"{e.full_name} has resigned", body=""))
    model = AnalyticsModel(kind="attrition", version=1, rows_used=100)
    sample.add(model)
    sample.flush()
    sample.add(AttritionScore(employee_id=e.id, model_id=model.id, score=0.4, scored_on=date(2026, 12, 1)))
    sample.add(Claim(employee_id=e.id, kind="reimbursement", category="medical", bill_date=date(2026, 10, 1), amount_claimed=10, amount_eligible=10, status="approved",
                     description=f"Bill of {e.full_name}", original_filename="bill.pdf"))
    sample.add(ApprovalRequest(workflow_id=sample.scalar(text("SELECT id FROM approval_workflows")), entity_type="manual_request", entity_id="1",
                               title=f"Request by {e.full_name}", requested_by_id=user.id, status="approved", module="approvals",
                               payload={"who": e.full_name}))
    sample.commit()
    e.status = "exited"
    sample.commit()
    return e, user


def everything(db) -> str:
    """Every value of every row, decrypted, as one text (with where it came from)."""
    db.expire_all()
    lines = []
    for mapper in Base.registry.mappers:
        for obj in db.scalars(select(mapper.class_)).unique():
            for attr in mapper.column_attrs:
                value = getattr(obj, attr.key)
                if value is not None and not isinstance(value, (int, float, bool)):
                    lines.append(f"{mapper.class_.__tablename__}.{attr.key}#{obj.__mapper__.primary_key_from_instance(obj)[0]}: {value!r}")
    return "\n".join(lines)


def names_of(e: Employee, user: User, sample) -> list[str]:
    uan = sample.scalar(select(PayProfile).where(PayProfile.employee_id == e.id))
    return [v for v in (e.full_name, e.email, user.email, "9812345670", "234123412346", "QWEPS1234K", "998877665544", "personal.mail@example.com",
                        "2913571", "12 Lake View", uan.uan if uan else None, uan.esic_number if uan else None) if v]


# ---- Access ----------------------------------------------------------------------------------
def test_export_holds_everything_the_person_may_see(client, sample, person):
    e, user = person
    user.hashed_password = make_user(sample, Role.EMPLOYEE).hashed_password
    sample.commit()
    from tests.conftest import PASSWORD

    res = client.get(f"{P}/me/export", headers=login(client, user.email, PASSWORD))
    assert res.status_code == 200 and "attachment" in res.headers["content-disposition"]
    data = res.json()
    assert data["employee"]["aadhaar_number"] == "234123412346" and data["employee"]["salary_structure"]
    counts = {
        ("attendance", "days"): (AttendanceDay, AttendanceDay.employee_id == e.id), ("leave", "requests"): (LeaveRequest, LeaveRequest.employee_id == e.id),
        ("payroll", "claims"): (Claim, Claim.employee_id == e.id), ("relations", "appraisals"): (Appraisal, Appraisal.employee_id == e.id),
        ("recruitment", "candidate"): (Candidate, Candidate.email == "personal.mail@example.com"),
        ("onboarding", "joiner"): (Onboarding, Onboarding.employee_id == e.id), ("relations", "grievances"): (Grievance, Grievance.employee_id == e.id),
    }
    for (section, part), (model, condition) in counts.items():
        assert len(data[section][part]) == sample.scalar(select(func.count()).select_from(model).where(condition)), f"{section}.{part}"
    assert data["payroll"]["payslips"] and data["payroll"]["payslips"][0]["amounts"]["net_pay"] > 0
    assert data["exit"][0]["letters"] and data["recruitment"]["offers"][0]["annual_ctc"] == 2_913_571
    assert [g["subject"] for g in data["relations"]["anonymous_grievances"]] == ["Unnamed matter"]  # only in their own export
    raw = res.text
    assert "A confidential remark" not in raw and "hashed_password" not in raw and "stored_filename" not in raw and "reporter_key" not in raw
    by_hr = client.get(f"{P}/employees/{e.id}/export", headers=hr_headers(client, sample))
    assert by_hr.status_code == 200 and "Unnamed matter" not in by_hr.text
    log = sample.scalar(select(AuditLog).where(AuditLog.action == "export", AuditLog.entity_id == str(e.id)).order_by(AuditLog.id.desc()))
    assert log and "234123412346" not in json.dumps(log.new_values)


def test_export_permissions(client, db, auth_as):
    other = make_employee(db)
    for role in (Role.MANAGER, Role.EMPLOYEE):
        _, headers = auth_as(role, employee=make_employee(db))
        assert client.get(f"{P}/employees/{other.id}/export", headers=headers).status_code == 403
    _, hr = auth_as(Role.HR)
    assert client.get(f"{P}/employees/999999/export", headers=hr).status_code == 404


# ---- Erasure ---------------------------------------------------------------------------------
def test_erasure_leaves_no_trace_of_the_person(client, sample, person):
    e, user = person
    who, e_id, u_id = names_of(e, user, sample), e.id, user.id
    before = everything(sample)
    assert all(w in before for w in who), [w for w in who if w not in before]
    own = {d.stored_filename for d in sample.scalars(select(EmployeeDocument).where(EmployeeDocument.employee_id == e_id))}
    own |= set(sample.scalars(select(Payslip.stored_filename).where(Payslip.employee_id == e_id, Payslip.stored_filename.is_not(None))))
    own |= set(sample.scalars(select(CandidateDocument.stored_filename)))
    on_disk = {f.name for f in Path(settings.upload_dir).rglob("*")}
    assert len(own) >= 3 and own <= on_disk
    slips = [(p.id, p.net_pay) for p in sample.scalars(select(Payslip).where(Payslip.employee_id == e_id)).unique()]
    days = sample.scalar(select(func.count(AttendanceDay.id)).where(AttendanceDay.employee_id == e_id))
    others = sample.scalar(select(func.count(Employee.id)).where(Employee.anonymized.is_(False)))

    headers = hr_headers(client, sample)
    req = client.post(f"{P}/requests", headers=headers, json={"request_type": "erasure", "employee_id": e_id, "reason": f"{who[0]} asked"})
    assert req.status_code in (200, 201), req.text
    done = client.post(f"{P}/requests/{req.json()['id']}/resolve", headers=headers, json={"action": "complete", "note": "Done"})
    assert done.status_code == 200, done.text

    after = everything(sample)
    # (payslips keep the UAN and ESIC number inside their encrypted amounts: they are the PF and ESIC records)
    left = [line[:200] for line in after.splitlines() for w in who if w in line and not line.startswith("pay_payslips.amounts")]
    assert not left, "\n".join(left[:20])
    assert not own & {f.name for f in Path(settings.upload_dir).rglob("*")}
    e = sample.get(Employee, e_id)
    assert e.anonymized and e.full_name == f"Erased #{e_id}" and e.aadhaar_number is None and e.salary_structure is None
    assert e.employee_code and e.joining_date  # statutory
    assert [(p.id, p.net_pay) for p in sample.scalars(select(Payslip).where(Payslip.employee_id == e_id)).unique()] == slips
    assert sample.scalar(select(func.count(AttendanceDay.id)).where(AttendanceDay.employee_id == e_id)) == days
    u = sample.get(User, u_id)
    assert not u.is_active and u.full_name == "Erased user"
    assert sample.scalar(select(Grievance.description).where(Grievance.reference == "GRV-9002")) == "Nobody may know who wrote this"
    case = sample.scalar(select(ERCase).where(ERCase.description.contains("and a colleague")))
    assert "[erased]" in case.title and e_id not in case.employee_ids and "colleague" in case.description
    assert sample.scalar(select(func.count(Employee.id)).where(Employee.anonymized.is_(False))) == others - 1  # nobody else
    log = sample.scalar(select(AuditLog).where(AuditLog.action == "erase"))
    assert log and log.entity_id == str(e_id) and log.user_id
    # It can be repeated without harm, and the screens still work
    privacy.erase_employee(sample, sample.get(Employee, e_id))
    sample.commit()
    for url in (f"employees/{e_id}", "employees", "exits/cases", "relations/grievances", "recruitment/candidates", "audit", "approvals/inbox"):
        res = client.get(f"{V1}/{url}", headers=headers)
        assert res.status_code == 200 or url == "exits/cases", f"{url}: {res.status_code}"


def test_erasure_rules(client, sample):
    headers = hr_headers(client, sample)
    hr = sample.scalar(select(User).where(User.role == Role.HR))
    active = sample.scalar(select(Employee).join(Payslip, Payslip.employee_id == Employee.id).where(Employee.status == "active", Employee.id != (hr.employee_id or 0)))

    def ask(employee_id):
        res = client.post(f"{P}/requests", headers=headers, json={"request_type": "erasure", "employee_id": employee_id})
        assert res.status_code in (200, 201), res.text
        return res.json()["id"]

    n = ask(active.id)
    res = client.post(f"{P}/requests/{n}/resolve", headers=headers, json={"action": "complete"})
    assert res.status_code == 400 and res.json()["code"] == "still_employed"
    assert client.post(f"{P}/requests/{n}/resolve", headers=headers, json={"action": "reject", "note": "Still employed"}).status_code == 200
    assert client.post(f"{P}/requests/{n}/resolve", headers=headers, json={"action": "complete"}).status_code == 400  # handled already
    if hr.employee_id:
        mine = ask(hr.employee_id)
        assert client.post(f"{P}/requests/{mine}/resolve", headers=headers, json={"action": "complete"}).status_code == 403
    sample.expire_all()
    assert not sample.get(Employee, active.id).anonymized


def test_candidates_can_be_erased_until_they_join(client, sample, person):
    headers = hr_headers(client, sample)
    joined = sample.scalar(select(Candidate).where(Candidate.email == "personal.mail@example.com"))
    res = client.delete(f"{V1}/recruitment/candidates/{joined.id}", headers=headers)
    assert res.status_code in (400, 409) and res.json()["code"] == "joined"
    other = sample.scalar(select(Candidate).join(Application, Application.candidate_id == Candidate.id).join(Interview, Interview.application_id == Application.id))
    other_id, name, email = other.id, other.full_name, other.email
    assert client.delete(f"{V1}/recruitment/candidates/{other_id}", headers=headers).status_code in (200, 204)
    left = [line[:200] for line in everything(sample).splitlines() if name in line or (email and email in line)]
    assert not left, "\n".join(left[:10])


def test_deleting_an_employee_removes_their_files_but_never_payroll_records(client, sample):
    headers = login(client, sample.scalar(select(User).where(User.role == Role.ADMIN)).email, DEMO_PASSWORD)
    paid = sample.scalar(select(Employee).join(Payslip, Payslip.employee_id == Employee.id).where(Payslip.stored_filename.is_not(None)))
    res = client.delete(f"{V1}/employees/{paid.id}", headers=headers)
    assert res.status_code in (400, 409), res.text
    new = make_employee(sample)
    new_id = new.id
    doc = client.post(f"{V1}/employees/{new_id}/documents", headers=headers, files={"file": ("a.pdf", PDF)})
    assert doc.status_code == 201
    stored = sample.scalar(select(EmployeeDocument.stored_filename).where(EmployeeDocument.employee_id == new_id))
    assert documents.read_bytes(stored) == PDF
    assert client.delete(f"{V1}/employees/{new_id}", headers=headers).status_code in (200, 204)
    assert not list(Path(settings.upload_dir).rglob(stored))


# ---- Consent ---------------------------------------------------------------------------------
def test_consent_is_recorded_and_can_be_withdrawn(client, db, auth_as):
    me, other = make_employee(db), make_employee(db)
    user, headers = auth_as(Role.EMPLOYEE, employee=me)
    start = {c["purpose"]: c for c in client.get(f"{P}/consents/{me.id}", headers=headers).json()}
    assert set(start) == set(privacy.CONSENT_PURPOSES) and all(c["granted"] is None for c in start.values())
    for granted in (True, False):
        res = client.post(f"{P}/consents/{me.id}", headers=headers, json={"purpose": "communications", "granted": granted})
        assert res.status_code == 200
        now = next(c for c in res.json() if c["purpose"] == "communications")
        assert now["granted"] is granted and now["notice_version"] == privacy.NOTICE_VERSION
    history = db.scalars(select(ConsentRecord).where(ConsentRecord.employee_id == me.id).order_by(ConsentRecord.id)).all()
    assert [c.granted for c in history] == [True, False] and all(c.recorded_by_id == user.id for c in history)  # nothing is overwritten
    assert client.post(f"{P}/consents/{me.id}", headers=headers, json={"purpose": "nothing", "granted": True}).status_code in (400, 422)
    for method, kw in (("GET", {}), ("POST", {"json": {"purpose": "communications", "granted": True}})):
        assert client.request(method, f"{P}/consents/{other.id}", headers=headers, **kw).status_code in (403, 404)


def test_refusing_analytics_removes_the_risk_estimate(client, sample):
    model = AnalyticsModel(kind="attrition", version=1, rows_used=100)
    sample.add(model)
    sample.flush()
    first, second = sample.scalars(select(Employee.id).where(Employee.status == "active").order_by(Employee.id).limit(2))
    sample.add_all(AttritionScore(employee_id=i, model_id=model.id, score=0.4, scored_on=date(2026, 12, 1)) for i in (first, second))
    sample.commit()
    headers = hr_headers(client, sample)
    assert client.post(f"{P}/consents/{first}", headers=headers, json={"purpose": "analytics", "granted": False}).status_code == 200
    sample.expire_all()
    assert sample.scalars(select(AttritionScore.employee_id)).all() == [second]


def test_survey_answers_of_an_erased_person_keep_no_text(sample, person):
    e, _ = person
    survey = sample.scalar(select(SurveyResponse))
    survey.employee_id = e.id
    sample.commit()
    sid = survey.id
    privacy.erase_employee(sample, e)
    sample.commit()
    sample.expire_all()
    r = sample.get(SurveyResponse, sid)
    assert r.employee_id is None and not any(isinstance(v, str) and len(v) > 20 for v in r.answers.values())
