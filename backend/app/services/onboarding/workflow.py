"""
Onboarding workflow: joiners, checklists, documents, the step rules and the HRMS entry.

Steps (the joiner detail stepper):
    documents        every required document uploaded (not rejected)
    verification     every required document Verified by HR, and technical validation passed
    employee_record  employee master record created (code generated, IDs copied encrypted)
    it               every IT checklist item done or not applicable
    project          reporting manager plus a project or site assigned
    induction        added to at least one induction session and attended all of them
    complete         HR marked onboarding complete (needs all of the above)

A candidate moved to "Joined" in Recruitment gets a joiner record automatically
(`create_from_application`, registered as a recruitment `on_joined` hook).
"""
from __future__ import annotations

import logging
import secrets
import string
from datetime import date

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ConflictError
from app.core.security import hash_password, password_policy_errors
from app.db.base import utcnow
from app.models.employee import Designation, Employee
from app.models.misc import EmployeeDocument
from app.models.onboarding import (
    DocStatus, DocType, Onboarding, OnboardingDocument, OnboardingStatus, OnboardingTask, TaskCategory, TaskStatus, TechResult,
)
from app.models.recruitment import Application, CandidateDocument, Offer, OfferStatus
from app.models.user import User
from app.schemas.employee import EmployeeCreate
from app.services import documents, notifications
from app.services import employees as employee_service
from app.services.onboarding import codes, verification
from app.services.recruitment import pipeline

logger = logging.getLogger(__name__)

DOC_LABELS = {
    DocType.AADHAAR: "Aadhaar card", DocType.PAN: "PAN card", DocType.EDUCATION: "Education certificate",
    DocType.EXPERIENCE: "Experience / relieving letter", DocType.PHOTO: "Photograph", DocType.ADDRESS: "Address proof",
    DocType.OTHER: "Other document",
}
# Where verified onboarding documents land in the employee's documents
EMPLOYEE_DOC_CATEGORY = {DocType.AADHAAR: "id_proof", DocType.PAN: "id_proof", DocType.EDUCATION: "education",
                         DocType.EXPERIENCE: "experience_letter", DocType.ADDRESS: "address_proof",
                         DocType.PHOTO: "other", DocType.OTHER: "other"}

DEFAULT_TECH_TASKS = ["Skills assessment reviewed", "Previous project work discussed", "Tools and tech stack walkthrough",
                      "Development environment / role tools set up"]
DEFAULT_IT_TASKS = ["Laptop issued", "Company email ID created", "System access (VPN, HRMS, project tools)", "ID and access card"]

STEPS = [("documents", "Documents"), ("verification", "Verification"), ("employee_record", "Employee record"),
         ("it", "IT"), ("project", "Project"), ("induction", "Induction"), ("complete", "Complete")]
DONE_TASK = (TaskStatus.DONE, TaskStatus.NOT_APPLICABLE)


# ---------------------------------------------------------------------------
# Creating joiners
# ---------------------------------------------------------------------------
def add_default_tasks(onb: Onboarding) -> None:
    for i, title in enumerate(DEFAULT_TECH_TASKS):
        onb.tasks.append(OnboardingTask(category=TaskCategory.TECHNICAL, title=title, sort_order=i))
    for i, title in enumerate(DEFAULT_IT_TASKS):
        onb.tasks.append(OnboardingTask(category=TaskCategory.IT, title=title, sort_order=i))


def _notify_new_joiner(db: Session, onb: Onboarding, actor: User | None) -> None:
    title = f"New joiner: {onb.full_name}"
    body = f"{onb.designation}, joining {onb.joining_date.strftime('%d %b %Y')}. Start the onboarding checklist."
    link = f"/onboarding/{onb.id}"
    hr_users = db.scalars(select(User).where(User.role == "hr", User.is_active.is_(True))).all()
    targets = {u.id for u in hr_users}
    if onb.manager_id:
        mgr_user = db.scalar(select(User).where(User.employee_id == onb.manager_id, User.is_active.is_(True)))
        if mgr_user:
            targets.add(mgr_user.id)
    targets.discard(actor.id if actor else None)
    notifications.notify(db, targets, title, body, link=link, category="info")


def create_joiner(db: Session, data: dict, actor: User | None) -> Onboarding:
    onb = Onboarding(**data, status=OnboardingStatus.IN_PROGRESS, created_by_id=actor.id if actor else None)
    add_default_tasks(onb)
    db.add(onb)
    db.flush()
    _notify_new_joiner(db, onb, actor)
    return onb


@pipeline.on_joined
def create_from_application(db: Session, app: Application, actor: User | None) -> Onboarding:
    """Recruitment hook: the candidate joined -> start onboarding (idempotent per application)."""
    existing = db.scalar(select(Onboarding).where(Onboarding.application_id == app.id))
    if existing:
        return existing
    cand, job = app.candidate, app.job
    offer = db.scalar(select(Offer).where(Offer.application_id == app.id, Offer.status == OfferStatus.ACCEPTED)
                      .order_by(Offer.created_at.desc()))
    manager_emp_id = None
    if job.hiring_manager_id:
        hm = db.get(User, job.hiring_manager_id)
        manager_emp_id = hm.employee_id if hm else None
    onb = create_joiner(db, {
        "application_id": app.id, "candidate_id": cand.id, "offer_id": offer.id if offer else None,
        "full_name": cand.full_name, "email": (cand.email or "").lower() or None, "phone": cand.phone,
        "designation": offer.designation if offer else job.title, "department_id": job.department_id,
        "joining_date": offer.joining_date if offer else date.today(), "annual_ctc": str(offer.annual_ctc) if offer else None,
        "requires_experience_letter": bool(cand.total_experience and cand.total_experience > 0),
        "manager_id": manager_emp_id,
    }, actor)
    logger.info("Onboarding started from recruitment", extra={"onboarding_id": onb.id, "application_id": app.id})
    return onb


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------
def required_documents(onb: Onboarding) -> list[str]:
    req = [DocType.AADHAAR, DocType.PAN, DocType.EDUCATION]
    if onb.requires_experience_letter:
        req.append(DocType.EXPERIENCE)
    return [str(r) for r in req]


def missing_documents(onb: Onboarding) -> list[str]:
    have = {d.doc_type for d in onb.documents if d.status != DocStatus.REJECTED}
    return [t for t in required_documents(onb) if t not in have]


def expected(onb: Onboarding) -> verification.Expected:
    return verification.Expected(onb.full_name, onb.date_of_birth, onb.aadhaar_number, onb.pan_number)


def add_document(db: Session, onb: Onboarding, *, stream, filename: str, doc_type: str, actor: User) -> OnboardingDocument:
    if doc_type not in DocType.__members__.values():
        raise AppError("Unknown document type", code="invalid_doc_type")
    stored = documents.store_stream(stream, filename, allowed=verification.DOCUMENT_EXTENSIONS)
    extraction = verification.extract_text(stored.original_filename, documents.read_bytes(stored.stored_filename))
    doc = OnboardingDocument(
        onboarding_id=onb.id, doc_type=doc_type, original_filename=stored.original_filename, stored_filename=stored.stored_filename,
        content_type=stored.content_type, size_bytes=stored.size_bytes, sha256=stored.sha256, uploaded_by_id=actor.id,
        extracted_text=extraction.text or None, extraction_method=extraction.method, extraction_note=extraction.note,
        checks=verification.run_checks(doc_type, extraction, expected(onb)),
    )
    db.add(doc)
    db.flush()
    db.refresh(onb)
    return doc


def recheck(onb: Onboarding) -> None:
    """Re-run the checks (e.g. after HR corrected the name, DOB or ID numbers)."""
    exp = expected(onb)
    for doc in onb.documents:
        extraction = verification.Extraction(doc.extracted_text or "", doc.extraction_method, doc.extraction_note)
        doc.checks = verification.run_checks(doc.doc_type, extraction, exp)


def review_document(doc: OnboardingDocument, decision: str, note: str | None, actor: User) -> None:
    if decision == DocStatus.REJECTED and not (note or "").strip():
        raise AppError("Add a note explaining why the document is rejected.", code="note_required")
    doc.status = decision
    doc.review_note = (note or "").strip() or None
    doc.reviewed_by_id = actor.id
    doc.reviewed_at = utcnow()


# ---------------------------------------------------------------------------
# Steps and progress
# ---------------------------------------------------------------------------
def _documents_verified(onb: Onboarding) -> bool:
    verified = {d.doc_type for d in onb.documents if d.status == DocStatus.VERIFIED}
    return all(t in verified for t in required_documents(onb))


def step_states(onb: Onboarding) -> list[dict]:
    it_tasks = [t for t in onb.tasks if t.category == TaskCategory.IT]
    tech_tasks = [t for t in onb.tasks if t.category == TaskCategory.TECHNICAL]
    sessions = onb.attendance
    missing = missing_documents(onb)
    unverified = [t for t in required_documents(onb) if t not in {d.doc_type for d in onb.documents if d.status == DocStatus.VERIFIED}]
    tech_open = [t for t in tech_tasks if t.status not in DONE_TASK]
    it_open = [t for t in it_tasks if t.status not in DONE_TASK]
    states = {
        "documents": (not missing, f"Missing: {', '.join(DOC_LABELS[DocType(t)] for t in missing)}" if missing else "All required documents uploaded"),
        "verification": (_documents_verified(onb) and onb.tech_result == TechResult.PASSED and not tech_open,
                         "; ".join(filter(None, [
                             f"{len(unverified)} document(s) to verify" if unverified else "",
                             f"{len(tech_open)} technical item(s) open" if tech_open else "",
                             {"pending": "technical validation pending", "failed": "technical validation failed"}.get(onb.tech_result, ""),
                         ])) or "Documents verified and technical validation passed"),
        "employee_record": (onb.employee_id is not None,
                            f"Employee {onb.employee.employee_code}" if onb.employee else "Create the employee record"),
        "it": (bool(it_tasks) and not it_open, f"{len(it_open)} IT item(s) open" if it_open else "IT set-up complete"),
        "project": (onb.manager_id is not None and (onb.project_id is not None or onb.site_id is not None),
                    "Assigned" if onb.manager_id and (onb.project_id or onb.site_id) else "Assign a manager and a project or site"),
        "induction": (bool(sessions) and all(a.attended for a in sessions),
                      "Induction complete" if sessions and all(a.attended for a in sessions)
                      else f"{sum(1 for a in sessions if a.attended)} of {len(sessions)} sessions attended" if sessions else "Not scheduled yet"),
        "complete": (onb.status == OnboardingStatus.COMPLETED, "Onboarding complete" if onb.status == OnboardingStatus.COMPLETED else "Not complete yet"),
    }
    return [{"id": key, "label": label, "done": states[key][0], "detail": states[key][1]} for key, label in STEPS]


def progress(onb: Onboarding) -> dict:
    steps = step_states(onb)
    done = sum(s["done"] for s in steps)
    current = next((s["id"] for s in steps if not s["done"]), "complete")
    return {"steps": steps, "percent": round(done * 100 / len(steps)), "current_step": current}


def ensure_in_progress(onb: Onboarding) -> None:
    if onb.status != OnboardingStatus.IN_PROGRESS:
        raise AppError(f"This onboarding is {onb.status.replace('_', ' ')}.", code="not_in_progress")


# ---------------------------------------------------------------------------
# Employee record (HRMS entry) + optional login
# ---------------------------------------------------------------------------
def temporary_password() -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(12)) + secrets.choice("!@#$%&*") + secrets.choice(string.digits)
        if not password_policy_errors(pw):
            return pw


def _copy_documents(db: Session, onb: Onboarding, emp: Employee, actor: User) -> int:
    """Verified onboarding documents (and the signed offer letter) go to the employee's documents."""
    copied = 0
    sources: list[tuple[str, str, str]] = [(d.stored_filename, d.original_filename, EMPLOYEE_DOC_CATEGORY[DocType(d.doc_type)])
                                           for d in onb.documents if d.status == DocStatus.VERIFIED]
    if onb.candidate_id:
        for cd in db.scalars(select(CandidateDocument).where(CandidateDocument.candidate_id == onb.candidate_id,
                                                             CandidateDocument.category == "offer_letter")):
            sources.append((cd.stored_filename, cd.original_filename, "offer_letter"))
    for stored_name, original, category in sources:
        try:
            f = documents.store_bytes(documents.read_bytes(stored_name), original)
        except Exception as exc:  # noqa: BLE001 - a missing file must not block the employee record
            logger.warning("Could not copy onboarding document", extra={"file": original, "error": str(exc)})
            continue
        db.add(EmployeeDocument(employee_id=emp.id, category=category, original_filename=f.original_filename,
                                stored_filename=f.stored_filename, content_type=f.content_type, size_bytes=f.size_bytes,
                                sha256=f.sha256, uploaded_by_id=actor.id))
        copied += 1
    return copied


def create_employee_record(db: Session, onb: Onboarding, data: dict, actor: User, *, create_login: bool) -> dict:
    ensure_in_progress(onb)
    if onb.employee_id:
        raise ConflictError("The employee record already exists.")
    unverified = [DOC_LABELS[DocType(t)] for t in required_documents(onb)
                  if t not in {d.doc_type for d in onb.documents if d.status == DocStatus.VERIFIED}]
    if unverified:
        raise AppError(f"Verify these documents first: {', '.join(unverified)}.", code="documents_not_verified")
    data = dict(data)
    if not data.get("employee_code"):
        data["employee_code"] = codes.next_code(db, year=data["joining_date"].year)
    try:
        payload = EmployeeCreate(**data, aadhaar_number=onb.aadhaar_number, pan_number=onb.pan_number,
                                 salary_structure={"ctc_annual": float(onb.annual_ctc)} if onb.annual_ctc else None)
    except ValidationError as exc:
        first = exc.errors()[0]
        raise AppError(str(first.get("msg", "Invalid employee data")).removeprefix("Value error, "), code="invalid_employee") from exc
    emp = employee_service.create_employee(db, payload.model_dump())
    onb.employee_id = emp.id
    onb.project_id, onb.site_id = emp.project_id, emp.site_id
    onb.manager_id = emp.manager_id or onb.manager_id
    if emp.manager_id is None and onb.manager_id:
        emp.manager_id = onb.manager_id
    copied = _copy_documents(db, onb, emp, actor)

    temp_password = None
    login_email = None
    if create_login:
        if db.scalar(select(User.id).where(User.email == emp.email)):
            raise ConflictError("A login with this email already exists.")
        temp_password = temporary_password()
        user = User(email=emp.email, full_name=emp.full_name, role="employee", employee_id=emp.id, hashed_password=hash_password(temp_password))
        db.add(user)
        db.flush()
        onb.user_id = user.id
        login_email = emp.email
        body = (f"Dear {emp.first_name},\n\nWelcome to {settings.company_name}! Your HRMS account is ready.\n\n"
                f"Sign in at: {notifications.app_url('/login')}\nEmail: {emp.email}\nTemporary password: {temp_password}\n\n"
                "Please change this password after you sign in (Settings -> Security).\n\n"
                f"Regards,\n{actor.full_name}\n{settings.company_name}")
        recipients = {emp.email, onb.email} - {None, ""}
        for to in recipients:
            notifications.queue_email(db, notifications.Email(to=to, subject=f"Your {settings.company_name} HRMS login", text=body,
                                                              html=notifications.render_email_html("Your HRMS login", body, None)))
    db.flush()
    return {"employee": emp, "documents_copied": copied, "login_email": login_email,
            # Shown once to HR only when email can't deliver it.
            "temporary_password": temp_password if create_login and not settings.smtp_enabled else None}


def designation_id_for(db: Session, title: str | None) -> int | None:
    if not title:
        return None
    return db.scalar(select(Designation.id).where(func.lower(Designation.name) == title.strip().lower()))


def complete(db: Session, onb: Onboarding, actor: User) -> None:
    ensure_in_progress(onb)
    open_steps = [s["label"] for s in step_states(onb) if not s["done"] and s["id"] != "complete"]
    if open_steps:
        raise AppError(f"Finish these steps first: {', '.join(open_steps)}.", code="steps_open")
    onb.status = OnboardingStatus.COMPLETED
    onb.completed_at = utcnow()
    targets = {u.id for u in db.scalars(select(User).where(User.role == "hr", User.is_active.is_(True)))} - {actor.id}
    if onb.user_id:
        targets.add(onb.user_id)
    notifications.notify(db, targets, f"Onboarding complete: {onb.full_name}",
                         f"{onb.full_name} ({onb.employee.employee_code if onb.employee else ''}) has completed onboarding.",
                         link=f"/onboarding/{onb.id}", category="success")
    db.flush()
