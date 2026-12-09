"""Shared helpers for the recruitment API: permission guards, lookups, serialisers."""
from __future__ import annotations

from fastapi import Depends
from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.errors import NotFoundError
from app.core.permissions import Action, Module
from app.models.recruitment import (
    Application,
    Candidate,
    Interview,
    InterviewFeedback,
    InterviewPanelist,
    Job,
    JobPanelMember,
    Offer,
    OfferStatus,
    SkillDictionary,
)
from app.models.user import User
from app.schemas.recruitment import ApplicationCard, ApplicationOut, CandidateOut, InterviewOut, JobOut
from app.services.permissions import has_permission

M = Module.RECRUITMENT
CanView = Depends(require_permission(M, Action.VIEW))
CanCreate = Depends(require_permission(M, Action.CREATE))
CanUpdate = Depends(require_permission(M, Action.UPDATE))
CanDelete = Depends(require_permission(M, Action.DELETE))
CanExport = Depends(require_permission(M, Action.EXPORT))


def can(db: Session, user: User, action: Action) -> bool:
    return has_permission(db, user.role, M, action)


# ---- Record-level scope -------------------------------------------------------------------
# HR and Admin work on every job. Everyone else with recruitment access (managers) sees jobs, the pipeline
# and masked candidates, but documents, interviews, feedback, emails and offers only where they are involved.
def is_recruiter(db: Session, user: User) -> bool:
    return can(db, user, Action.UPDATE)


def involved_applications(user: User) -> Select:
    """Ids of the applications this user works on: hiring manager, raised the requisition, on the job's panel
    or on an interview panel."""
    return select(Application.id).join(Job, Application.job_id == Job.id).where(or_(
        Job.hiring_manager_id == user.id, Job.created_by_id == user.id,
        Job.id.in_(select(JobPanelMember.job_id).where(JobPanelMember.user_id == user.id)),
        Application.id.in_(select(Interview.application_id).join(InterviewPanelist, InterviewPanelist.interview_id == Interview.id)
                           .where(InterviewPanelist.user_id == user.id))))


def works_on_application(db: Session, user: User, application_id: int) -> bool:
    return is_recruiter(db, user) or db.scalar(involved_applications(user).where(Application.id == application_id)) is not None


def works_with_candidate(db: Session, user: User, candidate_id: int) -> bool:
    return is_recruiter(db, user) or db.scalar(involved_applications(user).where(Application.candidate_id == candidate_id).limit(1)) is not None


def works_on_job(db: Session, user: User, job: Job) -> bool:
    return (is_recruiter(db, user) or user.id in (job.hiring_manager_id, job.created_by_id)
            or any(p.user_id == user.id for p in job.panel))


def is_hiring_manager(user: User, job: Job) -> bool:
    """The hiring manager approves the offer, so sees its amount."""
    return user.id == job.hiring_manager_id or (job.hiring_manager_id is None and user.id == job.created_by_id)


def hires_candidate(db: Session, user: User, candidate_id: int) -> bool:
    jobs = db.scalars(select(Job).join(Application, Application.job_id == Job.id).where(Application.candidate_id == candidate_id)).unique()
    return any(is_hiring_manager(user, j) for j in jobs)


def get_or_404(db: Session, model, obj_id: int, label: str):
    obj = db.get(model, obj_id)
    if obj is None:
        raise NotFoundError(f"{label} not found")
    return obj


def skill_dictionary(db: Session) -> list[tuple[str, list[str]]]:
    return [(s.name, s.aliases or []) for s in db.scalars(select(SkillDictionary).order_by(SkillDictionary.name))]


# ---- Serialisers -------------------------------------------------------------
def job_outs(db: Session, jobs: list[Job]) -> list[JobOut]:
    counts: dict[int, dict[str, int]] = {}
    rows = db.execute(select(Application.job_id, Application.stage, func.count()).where(Application.job_id.in_([j.id for j in jobs] or [-1]))
                      .group_by(Application.job_id, Application.stage))
    for job_id, stage, n in rows:
        counts.setdefault(job_id, {})[stage] = int(n)
    out = []
    for job in jobs:
        item = JobOut.model_validate(job)
        item.stage_counts = counts.get(job.id, {})
        out.append(item)
    return out


def job_out(db: Session, job: Job) -> JobOut:
    return job_outs(db, [job])[0]


def _mask_email(email: str | None) -> str | None:
    if not email or "@" not in email:
        return email
    local, domain = email.split("@", 1)
    return f"{local[:1]}***@{domain}"


def _mask_phone(phone: str | None) -> str | None:
    return f"{'X' * max(0, len(phone) - 4)}{phone[-4:]}" if phone else phone


def candidate_outs(db: Session, user: User, candidates: list[Candidate]) -> list[CandidateOut]:
    """Contact details and salary are masked unless the user has view_sensitive (DPDP minimum access)."""
    counts = dict(db.execute(select(Application.candidate_id, func.count()).where(Application.candidate_id.in_([c.id for c in candidates] or [-1]))
                             .group_by(Application.candidate_id)).all())
    allowed = can(db, user, Action.VIEW_SENSITIVE)
    result = []
    for c in candidates:
        out = CandidateOut.model_validate(c)
        out.application_count = int(counts.get(c.id, 0))
        if not allowed:
            out.email, out.phone = _mask_email(c.email), _mask_phone(c.phone)
            out.expected_salary = out.current_salary = None
            out.masked = True
        result.append(out)
    return result


def candidate_out(db: Session, user: User, c: Candidate) -> CandidateOut:
    return candidate_outs(db, user, [c])[0]


def feedback_avg(db: Session, application_id: int) -> float | None:
    avg = db.scalar(select(func.avg(InterviewFeedback.overall)).join(Interview, InterviewFeedback.interview_id == Interview.id)
                    .where(Interview.application_id == application_id))
    return round(float(avg), 2) if avg is not None else None


def application_outs(db: Session, apps: list[Application], schema: type[ApplicationCard] = ApplicationOut) -> list:
    ids = [a.id for a in apps] or [-1]
    averages = dict(db.execute(select(Interview.application_id, func.avg(InterviewFeedback.overall))
                               .join(InterviewFeedback, InterviewFeedback.interview_id == Interview.id)
                               .where(Interview.application_id.in_(ids)).group_by(Interview.application_id)).all())
    accepted = set(db.scalars(select(Offer.application_id).where(Offer.application_id.in_(ids), Offer.status == OfferStatus.ACCEPTED)))
    result = []
    for app in apps:
        out = schema.model_validate(app)
        avg = averages.get(app.id)
        out.feedback_avg = round(float(avg), 2) if avg is not None else None
        out.has_accepted_offer = app.id in accepted
        result.append(out)
    return result


def application_out(db: Session, app: Application) -> ApplicationOut:
    return application_outs(db, [app])[0]


def interview_out(db: Session, user: User, iv: Interview) -> InterviewOut:
    panel_ids = {p.user_id for p in iv.panelists}
    return InterviewOut(
        id=iv.id, application_id=iv.application_id, candidate=iv.application.candidate, job=iv.application.job,
        round_name=iv.round_name, starts_at=iv.starts_at, ends_at=iv.ends_at, mode=iv.mode, location=iv.location,
        status=iv.status, panel=[p.user for p in iv.panelists], feedback=list(iv.feedback), notes=iv.notes,
        can_give_feedback=user.id in panel_ids or can(db, user, Action.UPDATE),
    )
