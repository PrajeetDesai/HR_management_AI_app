"""
DPDP Act 2023 support.

- Consent: append-only consent records per purpose; the latest row wins.
- Right to access: `export_employee_data` returns what every module holds about a
  person as JSON (decrypted - only the person or privileged roles can call it).
- Right to erasure: `erase_employee` anonymises the person in every module, deletes
  their files and disables their login. What labour, tax and PF law requires employers
  to keep stays, but no longer points to a name: see TABLES. Adjust it to your legal advice.

Never touched by an erasure: anonymous grievances and anonymous survey answers. Nobody can see
who wrote them, and changing them at that moment would give the author away.
"""
from __future__ import annotations

import logging
import secrets
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import String, cast, delete, null, or_, select, update
from sqlalchemy.orm import Session

from app.db.base import Base, utcnow
from app.models.analytics import AttritionScore, RoleChange
from app.models.approval import ApprovalRequest
from app.models.employee import Employee
from app.models.exits import ExitCase, KTDocument, KTItem
from app.models.misc import AuditLog, ConsentRecord, DataSubjectRequest, EmployeeDocument, Notification
from app.models.onboarding import InductionAttendance, Onboarding, OnboardingDocument
from app.models.payroll import (
    AttendanceDay, Claim, LeaveBalance, LeaveRequest, OvertimeEntry, PayProfile, PayrollRun, Payslip, Punch, RunStatus, ShiftAssignment,
)
from app.models.recruitment import (
    Application, Candidate, CandidateDocument, CommunicationLog, Interview, InterviewFeedback, Offer, ApplicationStageHistory,
)
from app.models.relations import (
    Appraisal, ERCase, EventParticipant, Feedback, Grievance, IncrementProposal, SurveyQuestion, SurveyResponse,
)
from app.models.user import PasswordResetToken, RefreshToken, User
from app.models.workforce import BillableStatus, EmployeeMovement, EmployeeSkill, TrainingNomination
from app.services import documents
from app.services.audit import _json_safe
from app.services.auth import revoke_all

logger = logging.getLogger(__name__)
NOTICE_VERSION = "1.1"
CONSENT_PURPOSES = {
    "employment_records": "Maintaining employment and HR records",
    "payroll_processing": "Salary, tax and statutory deductions",
    "background_verification": "Pre-employment background checks",
    "communications": "HR announcements by email",
    "analytics": "Workforce analytics, including attrition risk estimates about you (seen only by HR and Admin)",
}

RETAINED_FIELDS = ("employee_code", "joining_date", "exit_date", "status", "department_id", "designation_id")

# Every table that holds something about a person, and what an erasure does with it.
# tests/test_privacy.py fails when a new table with a link to people is missing here.
TABLES = {
    "employees": "name, contact, identity, bank and salary details removed; code, dates, department and designation kept (statutory)",
    "users": "login disabled, name and email replaced",
    "refresh_tokens": "deleted",
    "password_reset_tokens": "deleted",
    "notifications": "deleted (theirs, and any that name them)",
    "audit_logs": "values removed from entries about them; entries about their actions keep no email or address",
    "consent_records": "kept as proof of consent, without the network address",
    "data_subject_requests": "kept as proof of the request, without the reason",
    "employee_documents": "deleted with their files",
    "approval_requests": "details and title removed",
    "approval_steps": "comments on their requests removed",
    "pay_profiles": "UAN, ESIC number and device ID removed",
    "pay_punches": "deleted",
    "pay_attendance": "days kept (wage records), notes removed",
    "pay_overtime": "hours kept (wage records), reasons removed",
    "pay_shift_assignments": "deleted",
    "pay_leave_balances": "deleted",
    "pay_leave_requests": "days kept (wage records), reasons removed",
    "pay_claims": "amounts kept (accounts), bill, description and trip removed",
    "pay_payslips": "amounts kept, encrypted (tax and PF records); PDFs deleted",
    "pay_compliance_files": "kept unchanged: statutory registers and returns already made (PF, ESIC, PT, salary register)",
    "wf_employee_skills": "deleted",
    "wf_movements": "kept without reasons",
    "wf_role_changes": "kept",
    "wf_billability": "kept without notes",
    "wf_training_nominations": "kept without comments",
    "er_feedback": "feedback about them deleted",
    "er_grievances": "named: subject, description and link removed; anonymous: not touched",
    "er_grievance_notes": "notes on their named grievances removed",
    "er_survey_responses": "named: link and free text removed; anonymous: not touched",
    "er_event_participants": "deleted",
    "er_appraisals": "comments removed, scores kept",
    "er_increments": "amounts and reason removed",
    "er_cases": "their name is removed; text is removed when it is only about them",
    "er_case_notes": "as er_cases",
    "ex_cases": "reason removed",
    "ex_clearances": "remarks removed",
    "ex_events": "texts removed",
    "ex_interviews": "free text removed, structured reasons kept",
    "ex_kt_items": "descriptions removed",
    "ex_kt_documents": "deleted with their files",
    "ex_letters": "text removed",
    "ex_settlements": "kept, encrypted (accounts)",
    "an_attrition_scores": "deleted",
    "onb_joiners": "name, contact, identity and pay details removed",
    "onb_documents": "deleted with their files",
    "onb_tasks": "notes removed",
    "onb_induction_attendance": "kept (attendance only)",
    "rec_candidates": "anonymised",
    "rec_candidate_documents": "deleted with their files",
    "rec_communications": "deleted",
    "rec_applications": "kept without scores and reasons",
    "rec_stage_history": "kept without notes",
    "rec_interviews": "kept without notes and place",
    "rec_interview_feedback": "comments removed",
    "rec_offers": "amount and text removed",
}
# Tables that refer to users only as the person who did the work (created, approved, owns, is assigned ...).
# They show "Erased user" afterwards.
WORK_RECORDS = {
    "an_models", "app_settings", "er_appraisal_cycles", "er_events", "er_surveys", "ex_contractor_documents", "ex_labour_laws",
    "ex_letter_templates", "onb_induction_sessions", "pay_runs", "pay_statutory_settings", "rec_interview_panelists", "rec_job_panel",
    "rec_jobs", "rec_vendor_notes", "st_items", "st_notes", "wf_trainings",
}
WITHHELD = [
    "Anonymous grievances and anonymous survey answers (stored so that nobody, including HR, can see who wrote them).",
    "Confidential notes other people wrote: feedback not shared with the employee, HR cases and internal grievance notes.",
    "Attrition risk estimates. Refuse the 'analytics' consent to have yours deleted and no new one made.",
]
_HIDDEN = {"hashed_password", "stored_filename", "photo_filename", "sha256", "reporter_key", "respondent_key", "ics_uid", "token_hash", "jti"}
ERASED = "Erased"


# =========================================================================================
# Consent
# =========================================================================================
def current_consents(db: Session, employee_id: int) -> dict[str, dict]:
    records = db.scalars(
        select(ConsentRecord).where(ConsentRecord.employee_id == employee_id).order_by(ConsentRecord.recorded_at)
    ).all()
    latest: dict[str, ConsentRecord] = {}
    for r in records:
        latest[r.purpose] = r
    return {
        purpose: {
            "purpose": purpose,
            "description": desc,
            "granted": latest[purpose].granted if purpose in latest else None,
            "recorded_at": latest[purpose].recorded_at if purpose in latest else None,
            "notice_version": latest[purpose].notice_version if purpose in latest else None,
        }
        for purpose, desc in CONSENT_PURPOSES.items()
    }


def record_consent(db: Session, employee_id: int, purpose: str, granted: bool, *, by_user_id: int,
                   ip: str | None, notice_version: str = NOTICE_VERSION) -> ConsentRecord:
    if purpose not in CONSENT_PURPOSES:
        raise ValueError(f"Unknown consent purpose '{purpose}'")
    rec = ConsentRecord(employee_id=employee_id, purpose=purpose, granted=granted, recorded_by_id=by_user_id,
                        ip_address=ip, notice_version=notice_version)
    db.add(rec)
    if purpose == "analytics" and not granted:  # no individual predictions without consent
        db.execute(delete(AttritionScore).where(AttritionScore.employee_id == employee_id))
    db.flush()
    return rec


# =========================================================================================
# Whose data: one person can be an employee, a login, a joiner and a candidate
# =========================================================================================
@dataclass
class Subject:
    employee: Employee
    user: User | None
    joiners: list[Onboarding]
    candidates: list[Candidate]
    applications: list[int] = field(default_factory=list)
    exits: list[ExitCase] = field(default_factory=list)


def joiner_for_candidate(db: Session, candidate_id: int) -> Onboarding | None:
    """The joiner record of a candidate who became an employee."""
    return db.scalars(select(Onboarding).where(Onboarding.candidate_id == candidate_id, Onboarding.employee_id.is_not(None))).unique().first()


def find_subject(db: Session, employee: Employee) -> Subject:
    user = db.scalar(select(User).where(User.employee_id == employee.id))
    joiners = db.scalars(select(Onboarding).where(or_(Onboarding.employee_id == employee.id,
                                                      Onboarding.user_id == (user.id if user else -1)))).unique().all()
    cand_ids = {j.candidate_id for j in joiners if j.candidate_id}
    candidates = db.scalars(select(Candidate).where(Candidate.id.in_(cand_ids or {-1}))).unique().all()
    s = Subject(employee, user, list(joiners), list(candidates))
    s.applications = list(db.scalars(select(Application.id).where(Application.candidate_id.in_(cand_ids or {-1}))))
    s.exits = list(db.scalars(select(ExitCase).where(ExitCase.employee_id == employee.id)).unique())
    return s


def has_payroll_records(db: Session, employee_id: int) -> bool:
    return db.scalar(select(Payslip.id).join(PayrollRun, Payslip.run_id == PayrollRun.id)
                     .where(Payslip.employee_id == employee_id, PayrollRun.status != RunStatus.DRAFT).limit(1)) is not None


# =========================================================================================
# Right to access
# =========================================================================================
def _row(obj) -> dict:
    return {c.key: _json_safe(getattr(obj, c.key)) for c in obj.__mapper__.column_attrs if c.key not in _HIDDEN}


def _rows(db: Session, model, *conditions, limit: int = 20_000) -> list[dict]:
    return [_row(o) for o in db.scalars(select(model).where(*conditions).order_by(model.id).limit(limit)).unique()]


def export_employee_data(db: Session, employee: Employee, *, own: bool = False) -> dict:
    """`own`: the employee exports their own data (adds what only they may see: their anonymous reports)."""
    s = find_subject(db, employee)
    e, u = employee.id, s.user.id if s.user else -1
    joiners, cands = [j.id for j in s.joiners] or [-1], [c.id for c in s.candidates] or [-1]
    apps = s.applications or [-1]
    interviews = list(db.scalars(select(Interview.id).where(Interview.application_id.in_(apps)))) or [-1]
    data = {
        "generated_at": utcnow().isoformat(),
        "withheld": WITHHELD,
        "employee": _row(employee) | {
            "department": employee.department.name if employee.department else None,
            "designation": employee.designation.name if employee.designation else None,
            "site": employee.site.name if employee.site else None,
            "project": employee.project.name if employee.project else None,
            "manager": employee.manager.full_name if employee.manager else None,
        },
        "user_account": _row(s.user) if s.user else None,
        "consents": _rows(db, ConsentRecord, ConsentRecord.employee_id == e),
        "data_requests": _rows(db, DataSubjectRequest, DataSubjectRequest.employee_id == e),
        "documents": _rows(db, EmployeeDocument, EmployeeDocument.employee_id == e),
        "recruitment": {
            "candidate": [_row(c) for c in s.candidates],
            "applications": _rows(db, Application, Application.candidate_id.in_(cands)),
            "stage_history": _rows(db, ApplicationStageHistory, ApplicationStageHistory.application_id.in_(apps)),
            "interviews": _rows(db, Interview, Interview.application_id.in_(apps)),
            "interview_feedback": [{k: v for k, v in r.items() if k != "reviewer_id"}
                                   for r in _rows(db, InterviewFeedback, InterviewFeedback.interview_id.in_(interviews))],
            "offers": _rows(db, Offer, Offer.application_id.in_(apps)),
            "emails": _rows(db, CommunicationLog, CommunicationLog.candidate_id.in_(cands)),
            "documents": _rows(db, CandidateDocument, CandidateDocument.candidate_id.in_(cands)),
        },
        "onboarding": {
            "joiner": [_row(j) for j in s.joiners],
            "documents": _rows(db, OnboardingDocument, OnboardingDocument.onboarding_id.in_(joiners)),
            "checklist": [{"category": t.category, "title": t.title, "status": t.status, "done_at": _json_safe(t.done_at)} for j in s.joiners for t in j.tasks],
            "induction": _rows(db, InductionAttendance, InductionAttendance.onboarding_id.in_(joiners)),
        },
        "attendance": {
            "days": _rows(db, AttendanceDay, AttendanceDay.employee_id == e),
            "punches": _rows(db, Punch, Punch.employee_id == e),
            "shifts": _rows(db, ShiftAssignment, ShiftAssignment.employee_id == e),
            "overtime": _rows(db, OvertimeEntry, OvertimeEntry.employee_id == e),
        },
        "leave": {"balances": _rows(db, LeaveBalance, LeaveBalance.employee_id == e), "requests": _rows(db, LeaveRequest, LeaveRequest.employee_id == e)},
        "payroll": {
            "profile": _rows(db, PayProfile, PayProfile.employee_id == e),
            "payslips": _rows(db, Payslip, Payslip.employee_id == e, Payslip.run_id.in_(select(PayrollRun.id).where(PayrollRun.status == RunStatus.LOCKED))),
            "claims": _rows(db, Claim, Claim.employee_id == e),
        },
        "workforce": {
            "skills": _rows(db, EmployeeSkill, EmployeeSkill.employee_id == e),
            "movements": _rows(db, EmployeeMovement, EmployeeMovement.employee_id == e),
            "role_changes": _rows(db, RoleChange, RoleChange.employee_id == e),
            "billability": _rows(db, BillableStatus, BillableStatus.employee_id == e),
            "training": _rows(db, TrainingNomination, TrainingNomination.employee_id == e),
        },
        "relations": {
            "feedback_received": _rows(db, Feedback, Feedback.employee_id == e, Feedback.shared.is_(True)),
            "feedback_given": _rows(db, Feedback, Feedback.giver_id == u),
            "grievances": _rows(db, Grievance, Grievance.employee_id == e),
            "survey_answers": _rows(db, SurveyResponse, SurveyResponse.employee_id == e),
            "events": _rows(db, EventParticipant, EventParticipant.employee_id == e),
            "appraisals": _rows(db, Appraisal, Appraisal.employee_id == e),
            "increments": _rows(db, IncrementProposal, IncrementProposal.employee_id == e, IncrementProposal.status == "approved"),
        },
        "exit": [_row(x) | {
            "clearances": [_row(c) for c in x.clearances], "events": [_row(ev) for ev in x.events], "interview": _row(x.interview) if x.interview else None,
            "handover": [_row(k) | {"documents": [_row(d) for d in k.documents]} for k in x.kt_items], "letters": [_row(letter) for letter in x.letters],
            "settlement": _row(x.settlement) if x.settlement and x.settlement.status == "approved" else None,
        } for x in s.exits],
        "approval_requests": _rows(db, ApprovalRequest, ApprovalRequest.requested_by_id == u),
        "notifications": _rows(db, Notification, Notification.user_id == u),
        "audit_trail": [_row(a) for a in db.scalars(
            select(AuditLog).where(or_((AuditLog.entity_type == "employees") & (AuditLog.entity_id == str(e)), AuditLog.user_id == u))
            .order_by(AuditLog.timestamp.desc()).limit(5000))],
    }
    if own and s.user:
        from app.services.relations import private_key

        data["relations"]["anonymous_grievances"] = _rows(db, Grievance, Grievance.reporter_key == private_key("grievance", s.user.id),
                                                          Grievance.anonymous.is_(True))
    return data


# =========================================================================================
# Files
# =========================================================================================
def _delete_files(rows: Iterable) -> None:
    for r in rows:
        if getattr(r, "stored_filename", None):
            documents.delete_file(r)


def _kt_documents(db: Session, employee_id: int) -> list[KTDocument]:
    return list(db.scalars(select(KTDocument).join(KTItem, KTDocument.item_id == KTItem.id).join(ExitCase, KTItem.exit_id == ExitCase.id)
                           .where(ExitCase.employee_id == employee_id)))


def delete_employee_files(db: Session, employee_id: int) -> None:
    """Every file stored for an employee record that is about to be deleted."""
    _delete_files(db.scalars(select(EmployeeDocument).where(EmployeeDocument.employee_id == employee_id)))
    _delete_files(db.scalars(select(Claim).where(Claim.employee_id == employee_id)).unique())
    _delete_files(db.scalars(select(Payslip).where(Payslip.employee_id == employee_id)).unique())
    _delete_files(_kt_documents(db, employee_id))
    emp = db.get(Employee, employee_id)
    if emp is not None and emp.photo_filename:
        documents.delete_stored(emp.photo_filename)


# =========================================================================================
# Right to erasure
# =========================================================================================
class _Eraser:
    """Collects the records that were changed, so their audit entries can be emptied at the end."""

    def __init__(self, db: Session):
        self.db = db
        self.touched: dict[str, set[str]] = defaultdict(set)

    def touch(self, *objects: Base) -> None:
        for o in objects:
            self.touched[o.__tablename__].add(str(o.id))

    def rows(self, model, *conditions) -> list:
        found = list(self.db.scalars(select(model).where(*conditions)).unique())
        self.touch(*found)
        return found

    def remove(self, rows: Iterable) -> None:
        rows = list(rows)
        _delete_files(rows)
        self.touch(*rows)
        for r in rows:
            self.db.delete(r)

    def approvals(self, entity_type: str, ids: Iterable, title: str) -> None:
        """Approval requests about these records, whoever submitted them."""
        wanted = [str(i) for i in ids]
        if wanted:
            self._strip(self.rows(ApprovalRequest, ApprovalRequest.entity_type == entity_type, ApprovalRequest.entity_id.in_(wanted)), title)

    def _strip(self, requests: list[ApprovalRequest], title: str) -> None:
        for r in requests:
            r.title, r.payload = title, None
            for step in r.steps:
                step.comments = None
                self.touch(step)

    def mentions(self, *texts: str | None) -> None:
        """Notifications (to anyone) that name the person."""
        for text in {t.strip() for t in texts if t and len(t.strip()) > 4}:
            self.db.execute(delete(Notification).where(or_(Notification.title.contains(text, autoescape=True),
                                                           Notification.body.contains(text, autoescape=True))))

    def scrub_audit(self) -> None:
        """Audit entries stay (who did what, when) but no longer hold values of the erased records."""
        self.db.flush()  # the entries written by this erasure hold the old values, too
        for entity, ids in self.touched.items():
            todo = sorted(ids)
            for i in range(0, len(todo), 400):
                self.db.execute(update(AuditLog).where(AuditLog.entity_type == entity, AuditLog.entity_id.in_(todo[i:i + 400]))
                                .values(old_values=null(), new_values={"erased": True}))


def _blank(obj, *fields: str, to="") -> None:
    for f in fields:
        setattr(obj, f, to)


def _erase_candidate_rows(x: _Eraser, cand: Candidate) -> None:
    """Everything recruitment holds about a candidate, except the candidate row itself."""
    db = x.db
    apps = x.rows(Application, Application.candidate_id == cand.id)
    ids = [a.id for a in apps] or [-1]
    offers = x.rows(Offer, Offer.application_id.in_(ids))
    x.approvals("offer", [o.id for o in offers], "Offer (erased)")
    for o in offers:
        o.document_id = o.annual_ctc = o.body = None
    db.flush()
    x.remove(db.scalars(select(CandidateDocument).where(CandidateDocument.candidate_id == cand.id)))
    x.remove(db.scalars(select(CommunicationLog).where(CommunicationLog.candidate_id == cand.id)))
    for a in apps:
        a.rejection_reason, a.score_details = None, {}
    for h in x.rows(ApplicationStageHistory, ApplicationStageHistory.application_id.in_(ids)):
        h.note = None
    interviews = x.rows(Interview, Interview.application_id.in_(ids))
    for iv in interviews:
        iv.notes, iv.location = "", None
    for f in x.rows(InterviewFeedback, InterviewFeedback.interview_id.in_([iv.id for iv in interviews] or [-1])):
        f.comments = ""
    x.mentions(cand.full_name, cand.email)


def _anonymise_candidate(x: _Eraser, cand: Candidate) -> None:
    _erase_candidate_rows(x, cand)
    x.touch(cand)
    cand.full_name = f"{ERASED} candidate"
    _blank(cand, "email", "phone", "location", "current_title", "current_company", "total_experience", "expected_salary", "current_salary",
           "notice_period_days", "source_detail", to=None)
    cand.skills, cand.education, cand.resume_text = [], [], ""


def erase_candidate(db: Session, cand: Candidate) -> None:
    """Delete a candidate who never joined: record, files, emails, offers; audit entries keep no values."""
    x = _Eraser(db)
    _erase_candidate_rows(x, cand)
    x.touch(cand)
    db.flush()
    db.delete(cand)
    x.scrub_audit()


def _erase_joiner(x: _Eraser, j: Onboarding) -> None:
    x.mentions(j.full_name, j.email)
    x.touch(j, *j.tasks)
    x.remove(list(j.documents))
    j.full_name = ERASED
    _blank(j, "email", "phone", "date_of_birth", "gender", "aadhaar_number", "pan_number", "annual_ctc", to=None)
    j.tech_remarks = ""
    for t in j.tasks:
        t.notes = ""


def _erase_exit(x: _Eraser, case: ExitCase) -> None:
    x.touch(case, *case.letters, *case.clearances, *case.events, *case.kt_items)
    case.reason = ""
    for letter in case.letters:
        letter.body = ""
    for c in case.clearances:
        c.remarks = ""
    for ev in case.events:
        ev.text = ""
    if case.interview:  # the structured reasons stay (anonymous); free text goes
        x.touch(case.interview)
        _blank(case.interview, "liked", "improve", "comments")
    for item in case.kt_items:
        item.description = ""
        for d in list(item.documents):
            documents.delete_file(d)
            x.touch(d)
            item.documents.remove(d)
    x.approvals("exit", [case.id], "Exit (erased)")
    if case.settlement:
        x.approvals("fnf", [case.settlement.id], "Full & final settlement (erased)")


def _erase_payroll(x: _Eraser, e: int) -> None:
    db = x.db
    for p in x.rows(PayProfile, PayProfile.employee_id == e):
        _blank(p, "uan", "esic_number", "biometric_id", to=None)
    db.execute(delete(Punch).where(Punch.employee_id == e))
    db.execute(delete(ShiftAssignment).where(ShiftAssignment.employee_id == e))
    db.execute(delete(LeaveBalance).where(LeaveBalance.employee_id == e))
    db.execute(update(AttendanceDay).where(AttendanceDay.employee_id == e).values(note=None))
    for slip in db.scalars(select(Payslip).where(Payslip.employee_id == e, Payslip.stored_filename.is_not(None))):
        _delete_files([slip])
        slip.stored_filename = None
    for o in x.rows(OvertimeEntry, OvertimeEntry.employee_id == e):
        o.reason, o.decision_note = "", None
    leaves = x.rows(LeaveRequest, LeaveRequest.employee_id == e)
    for r in leaves:
        r.reason = ""
    x.approvals("leave", [r.id for r in leaves], "Leave (erased)")
    claims = x.rows(Claim, Claim.employee_id == e)
    for c in claims:
        _delete_files([c])
        c.description, c.calculation, c.ocr, c.travel = "", {}, {}, None
        _blank(c, "stored_filename", "original_filename", "content_type", to=None)
    x.approvals("claim", [c.id for c in claims], "Claim (erased)")


def _erase_relations(x: _Eraser, employee: Employee, user: User | None, full_name: str) -> None:
    db, e = x.db, employee.id
    x.remove(db.scalars(select(Feedback).where(Feedback.employee_id == e)).unique())
    x.remove(db.scalars(select(EventParticipant).where(EventParticipant.employee_id == e)).unique())
    named = x.rows(Grievance, Grievance.employee_id == e, Grievance.anonymous.is_(False))
    for g in named:
        g.employee_id, g.subject, g.description, g.resolution, g.suggestion = None, f"{ERASED} on request", "", None, {}
        g.reporter_key = secrets.token_hex(32)  # no longer links to the person's other reports
        for n in g.notes:
            n.body = ""
            x.touch(n)
    text_questions = {str(i) for i in db.scalars(select(SurveyQuestion.id).where(SurveyQuestion.kind == "text"))}
    for r in x.rows(SurveyResponse, SurveyResponse.employee_id == e):
        r.employee_id, r.respondent_key = None, secrets.token_hex(32)
        r.answers = {k: v for k, v in (r.answers or {}).items() if k not in text_questions}
        r.sentiment = {}
    for a in x.rows(Appraisal, Appraisal.employee_id == e):
        a.self_comments = a.manager_comments = ""
    increments = x.rows(IncrementProposal, IncrementProposal.employee_id == e)
    for i in increments:
        i.current_ctc, i.proposed_ctc, i.reason = None, None, ""
    x.approvals("increment", [i.id for i in increments], "Increment (erased)")
    for case in db.scalars(select(ERCase)).unique():
        if e not in (case.employee_ids or []):
            continue
        x.touch(case, *case.notes)
        case.employee_ids = [i for i in case.employee_ids if i != e]
        if not case.employee_ids:
            case.title, case.description, case.outcome = f"{ERASED} on request", "", ""
        for obj, fields in [(case, ("title", "description", "outcome"))] + [(n, ("body",)) for n in case.notes]:
            for f in fields:
                text = "" if not case.employee_ids and f == "body" else (getattr(obj, f) or "").replace(full_name, "[erased]")
                setattr(obj, f, text)


def erase_employee(db: Session, employee: Employee) -> None:
    s = find_subject(db, employee)
    x = _Eraser(db)
    e, user = employee.id, s.user
    full_name, email, login = employee.full_name, employee.email, user.email if user else None
    x.touch(employee)

    for j in s.joiners:
        _erase_joiner(x, j)
    for c in s.candidates:
        _anonymise_candidate(x, c)
    for case in s.exits:
        _erase_exit(x, case)
    db.flush()
    x.remove(db.scalars(select(EmployeeDocument).where(EmployeeDocument.employee_id == e)))
    _erase_payroll(x, e)
    _erase_relations(x, employee, user, full_name)
    db.execute(delete(AttritionScore).where(AttritionScore.employee_id == e))
    x.remove(db.scalars(select(EmployeeSkill).where(EmployeeSkill.employee_id == e)).unique())
    for m in x.rows(EmployeeMovement, EmployeeMovement.employee_id == e):
        m.reason = ""
    for b in x.rows(BillableStatus, BillableStatus.employee_id == e):
        b.note = ""
    for n in x.rows(TrainingNomination, TrainingNomination.employee_id == e):
        n.feedback_comment = ""
    db.execute(update(ConsentRecord).where(ConsentRecord.employee_id == e).values(ip_address=None))
    for r in x.rows(DataSubjectRequest, DataSubjectRequest.employee_id == e):
        r.reason = None

    employee.first_name = ERASED
    employee.last_name = f"#{e}"
    employee.email = f"erased-{e}@invalid.local"
    for f in ("phone", "address", "date_of_birth", "gender", "aadhaar_number", "pan_number",
              "bank_account_number", "bank_ifsc", "bank_name", "salary_structure"):
        setattr(employee, f, None)
    if employee.photo_filename:
        documents.delete_stored(employee.photo_filename)
        employee.photo_filename = None
    employee.anonymized = True

    if user:
        x.touch(user)
        x._strip(x.rows(ApprovalRequest, ApprovalRequest.requested_by_id == user.id, ApprovalRequest.title.contains(full_name, autoescape=True)),
                 "Request (erased)")
        db.execute(delete(Notification).where(Notification.user_id == user.id))
        user.is_active = False
        user.email = f"erased-user-{user.id}@invalid.local"
        user.full_name = "Erased user"
        user.hashed_password = "!"  # matches no password
        revoke_all(db, user.id)
        db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id))
        db.execute(delete(RefreshToken).where(RefreshToken.user_id == user.id))
        db.execute(update(AuditLog).where(AuditLog.user_id == user.id).values(user_email=user.email, ip_address=None))
    x.mentions(full_name, email, login)
    x.scrub_audit()
    for address in {email, login} - {None}:  # e.g. failed sign-ins
        db.execute(update(AuditLog).where(AuditLog.user_email == address).values(user_email=None, ip_address=None))
        db.execute(update(AuditLog).where(cast(AuditLog.new_values, String).contains(address, autoescape=True)).values(new_values={"erased": True}))
    db.flush()
    logger.info("Employee data erased", extra={"employee_id": e, "records": sum(len(v) for v in x.touched.values())})

