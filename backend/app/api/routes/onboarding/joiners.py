"""Joiners: tracker list and KPIs, add a joiner, details (with audited reveal), edit, complete, cancel, welcome email."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api.deps import DB
from app.api.routes.onboarding.common import CanCreate, CanUpdate, CanView, can, get_joiner, joiner_out, list_item, scoped
from app.core.config import settings
from app.core.errors import AppError, PermissionDeniedError
from app.core.permissions import Action
from app.db.base import utcnow
from app.models.employee import Department, Employee
from app.models.onboarding import DocStatus, Onboarding, OnboardingStatus
from app.models.user import User
from app.schemas.common import Page
from app.schemas.onboarding import JoinerCreate, JoinerListItem, JoinerOut, JoinerUpdate, WelcomeDraft, WelcomeSend
from app.services import audit, notifications
from app.services.onboarding import texts, workflow
from app.services.recruitment.scheduling import as_utc
from app.services.search import words

router = APIRouter(prefix="/onboarding")


def _check_refs(db, data: dict) -> None:
    if data.get("department_id") and not db.get(Department, data["department_id"]):
        raise AppError("Department not found", code="invalid_reference")
    if data.get("manager_id") and not db.get(Employee, data["manager_id"]):
        raise AppError("Manager not found", code="invalid_reference")
    if data.get("technical_lead_id") and not db.get(User, data["technical_lead_id"]):
        raise AppError("Technical lead not found", code="invalid_reference")


@router.get("/summary", summary="KPIs for the onboarding tracker")
def summary(db: DB, user: User = CanView):
    today = date.today()
    active = db.scalars(scoped(db, user, select(Onboarding).where(Onboarding.status == OnboardingStatus.IN_PROGRESS))).unique().all()
    month_start = datetime.combine(today.replace(day=1), time.min, timezone.utc)
    steps = Counter(workflow.progress(o)["current_step"] for o in active)
    return {
        "in_progress": len(active),
        "joining_this_week": sum(1 for o in active if today <= o.joining_date <= today + timedelta(days=7)),
        "documents_to_review": sum(d.status == DocStatus.PENDING for o in active for d in o.documents),
        "completed_this_month": db.scalar(scoped(db, user, select(func.count()).select_from(Onboarding).where(
            Onboarding.status == OnboardingStatus.COMPLETED, Onboarding.completed_at >= month_start))) or 0,
        "steps": {key: steps.get(key, 0) for key, _ in workflow.STEPS},
    }


@router.get("", response_model=Page[JoinerListItem])
def list_joiners(db: DB, user: User = CanView, status: str | None = Query(None, max_length=15), search: str | None = Query(None, max_length=100),
                 step: str | None = Query(None, max_length=20), page: int = Query(1, ge=1, le=1_000_000), page_size: int = Query(20, ge=1, le=100)):
    stmt = scoped(db, user, select(Onboarding))
    if status:
        stmt = stmt.where(Onboarding.status == status)
    if search:
        stmt = stmt.where(words(search, Onboarding.full_name, Onboarding.designation, Onboarding.email))
    ordered = stmt.order_by(Onboarding.joining_date.desc(), Onboarding.id.desc())
    if not step:
        total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = db.scalars(ordered.offset((page - 1) * page_size).limit(page_size)).unique()
        return Page(items=[list_item(o) for o in rows], total=total, page=page, page_size=page_size)
    # The step is worked out from documents, tasks and sessions, so only open onboardings are looked at.
    if not status and step != "complete":
        ordered = ordered.where(Onboarding.status != OnboardingStatus.COMPLETED)
    items = [i for i in (list_item(o) for o in db.scalars(ordered).unique()) if i.current_step == step]
    return Page(items=items[(page - 1) * page_size: page * page_size], total=len(items), page=page, page_size=page_size)


@router.post("", response_model=JoinerOut, status_code=201, summary="Add a joiner directly (not from Recruitment)")
def create_joiner(body: JoinerCreate, db: DB, user: User = CanCreate):
    data = body.model_dump()
    _check_refs(db, data)
    if data.get("annual_ctc") is not None:
        data["annual_ctc"] = str(data["annual_ctc"])
    if data.get("email"):
        data["email"] = data["email"].lower()
    onb = workflow.create_joiner(db, data, user)
    db.commit()
    db.refresh(onb)
    return joiner_out(db, user, onb)


@router.get("/{onboarding_id}", response_model=JoinerOut)
def get_joiner_detail(onboarding_id: int, db: DB, user: User = CanView,
                      reveal: bool = Query(False, description="Unmasked Aadhaar/PAN/CTC (needs view_sensitive; audited)")):
    if reveal and not can(db, user, Action.VIEW_SENSITIVE):
        raise PermissionDeniedError("You don't have permission to view sensitive data.")
    onb = get_joiner(db, user, onboarding_id)
    if reveal:
        audit.log_event(db, "view_sensitive", "onb_joiners", onb.id)
        db.commit()
    return joiner_out(db, user, onb, reveal=reveal)


@router.patch("/{onboarding_id}", response_model=JoinerOut, summary="Edit the joiner's details (document checks re-run)")
def update_joiner(onboarding_id: int, body: JoinerUpdate, db: DB, user: User = CanUpdate):
    onb = get_joiner(db, user, onboarding_id)
    workflow.ensure_in_progress(onb)
    data = body.model_dump(exclude_unset=True)
    if {"aadhaar_number", "pan_number", "annual_ctc"} & data.keys() and not can(db, user, Action.VIEW_SENSITIVE):
        raise PermissionDeniedError("You don't have permission to edit ID numbers or CTC.")
    if onb.employee_id and {"aadhaar_number", "pan_number"} & data.keys():
        raise AppError("The employee record exists - change ID numbers on the employee instead.", code="locked")
    _check_refs(db, data)
    if "annual_ctc" in data and data["annual_ctc"] is not None:
        data["annual_ctc"] = str(data["annual_ctc"])
    if data.get("email"):
        data["email"] = data["email"].lower()
    for k, v in data.items():
        if v is not None or k in {"phone", "date_of_birth", "gender", "aadhaar_number", "pan_number", "department_id", "email"}:
            setattr(onb, k, v)
    dob, joining = onb.date_of_birth, onb.joining_date
    if dob and dob >= joining:
        raise AppError("Date of birth must be before the joining date", code="bad_dates")
    workflow.recheck(onb)
    db.commit()
    db.refresh(onb)
    return joiner_out(db, user, onb)


@router.post("/{onboarding_id}/complete", response_model=JoinerOut, summary="Mark onboarding complete (all steps done)")
def complete(onboarding_id: int, db: DB, user: User = CanUpdate):
    onb = get_joiner(db, user, onboarding_id)
    workflow.complete(db, onb, user)
    db.commit()
    db.refresh(onb)
    return joiner_out(db, user, onb)


@router.post("/{onboarding_id}/cancel", response_model=JoinerOut, summary="Cancel (e.g. the joiner did not join)")
def cancel(onboarding_id: int, db: DB, user: User = CanUpdate):
    onb = get_joiner(db, user, onboarding_id)
    workflow.ensure_in_progress(onb)
    if onb.employee_id:
        raise AppError("The employee record already exists - mark the employee as exited instead.", code="has_employee")
    onb.status = OnboardingStatus.CANCELLED
    db.commit()
    db.refresh(onb)
    return joiner_out(db, user, onb)


@router.post("/{onboarding_id}/reopen", response_model=JoinerOut)
def reopen(onboarding_id: int, db: DB, user: User = CanUpdate):
    onb = get_joiner(db, user, onboarding_id)
    if onb.status == OnboardingStatus.IN_PROGRESS:
        raise AppError("This onboarding is already in progress.", code="bad_status")
    onb.status, onb.completed_at = OnboardingStatus.IN_PROGRESS, None
    db.commit()
    db.refresh(onb)
    return joiner_out(db, user, onb)


# ---- Welcome email --------------------------------------------------------------------
def _welcome_values(onb: Onboarding, user: User) -> dict:
    lines = [f"- {a.session.title}: {as_utc(a.session.starts_at).astimezone(ZoneInfo(settings.interview_timezone)).strftime('%a %d %b, %I:%M %p')}"
             + (f" ({a.session.location})" if a.session.location else "") for a in sorted(onb.attendance, key=lambda a: a.session.starts_at)]
    return {"first_name": onb.full_name.split()[0], "designation": onb.designation,
            "joining_date": onb.joining_date.strftime("%A %d %B %Y"), "manager_name": onb.manager.full_name if onb.manager else "to be confirmed",
            "sender_name": user.full_name, "induction_lines": "\n".join(lines)}


@router.post("/{onboarding_id}/welcome/draft", response_model=WelcomeDraft, summary="Draft a welcome email (AI or template)")
def welcome_draft(onboarding_id: int, db: DB, user: User = CanUpdate):
    onb = get_joiner(db, user, onboarding_id)
    subject, body, source = texts.draft_welcome(_welcome_values(onb, user))
    return WelcomeDraft(subject=subject, body=body, source=source, to=onb.email)


@router.post("/{onboarding_id}/welcome/send", response_model=JoinerOut, summary="Send the welcome email HR reviewed")
def welcome_send(onboarding_id: int, body: WelcomeSend, db: DB, user: User = CanUpdate):
    onb = get_joiner(db, user, onboarding_id)
    if not onb.email:
        raise AppError("Add the joiner's email address first.", code="no_email")
    notifications.queue_email(db, notifications.Email(to=onb.email, subject=body.subject, text=body.body,
                                                      html=notifications.render_email_html(body.subject, body.body, None)))
    onb.welcome_sent_at = utcnow()
    db.commit()
    db.refresh(onb)
    return joiner_out(db, user, onb)

