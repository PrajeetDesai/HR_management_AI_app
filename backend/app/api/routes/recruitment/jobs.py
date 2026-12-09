"""Jobs (requisitions), JD generation, screening/ranking, matching, benchmarking and panels."""
from __future__ import annotations

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api.deps import DB
from app.api.routes.recruitment.common import (
    CanCreate, CanDelete, CanUpdate, CanView, application_outs, can, candidate_outs, feedback_avg, get_or_404, job_out, job_outs,
    skill_dictionary,
)
from app.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Role
from app.db.base import utcnow
from app.models.approval import ApprovalStatus
from app.models.employee import Department
from app.models.recruitment import (
    Application, Candidate, Interview, InterviewFeedback, InterviewStatus, Job, JobPanelMember, JobStatus, Offer,
    OfferStatus, Stage,
)
from app.models.user import User
from app.schemas.common import Message, Page
from app.schemas.recruitment import (
    AddCandidates, ApplicationOut, JDGenerateRequest, JobCreate, JobOut, JobStatusChange, JobUpdate, PanelMemberIn,
    PanelMemberOut, PanelMemberUpdate, TextDraft, UserMini,
)
from app.services import approval_engine as approvals
from app.services.permissions import has_permission
from app.services.recruitment import pipeline, scoring, texts
from app.services.search import words

router = APIRouter()


def _next_code(db) -> str:
    last = db.scalar(select(func.max(Job.id))) or 0
    code = f"JOB-{last + 1:04d}"
    while db.scalar(select(Job.id).where(Job.code == code)):
        last += 1
        code = f"JOB-{last + 1:04d}"
    return code


def _can_edit(db, user: User, job: Job) -> bool:
    if can(db, user, Action.UPDATE):
        return True
    return job.created_by_id == user.id and job.status in (JobStatus.DRAFT, JobStatus.REJECTED)


def _check_refs(db, data: dict) -> None:
    if data.get("department_id") and not db.get(Department, data["department_id"]):
        raise AppError("Department not found", code="invalid_reference")
    if data.get("hiring_manager_id"):
        hm = db.get(User, data["hiring_manager_id"])
        if not hm or not hm.is_active:
            raise AppError("Hiring manager not found", code="invalid_reference")


# ---- Summary ---------------------------------------------------------------
@router.get("/summary", summary="KPIs and funnel for the recruitment home page")
def summary(db: DB, _: User = CanView):
    from datetime import timedelta

    now = utcnow()
    stages = dict(db.execute(select(Application.stage, func.count()).join(Job).where(Job.status.in_([JobStatus.OPEN, JobStatus.ON_HOLD]))
                             .group_by(Application.stage)).all())
    return {
        "kpis": {
            "open_jobs": db.scalar(select(func.count()).select_from(Job).where(Job.status == JobStatus.OPEN)) or 0,
            "pending_requisitions": db.scalar(select(func.count()).select_from(Job).where(Job.status == JobStatus.PENDING_APPROVAL)) or 0,
            "active_candidates": sum(v for k, v in stages.items() if k in pipeline.ACTIVE_STAGES),
            "interviews_next_7_days": db.scalar(select(func.count()).select_from(Interview).where(
                Interview.status == InterviewStatus.SCHEDULED, Interview.starts_at >= now, Interview.starts_at < now + timedelta(days=7))) or 0,
            "offers_pending": db.scalar(select(func.count()).select_from(Offer).where(
                Offer.status.in_([OfferStatus.PENDING_APPROVAL, OfferStatus.APPROVED, OfferStatus.SENT]))) or 0,
            "candidates_total": db.scalar(select(func.count()).select_from(Candidate)) or 0,
        },
        "funnel": [{"stage": s.value, "label": pipeline.STAGE_LABELS[s], "count": int(stages.get(s.value, 0))} for s in pipeline.STAGE_LABELS],
    }


@router.get("/users", response_model=list[UserMini], summary="Users who can be hiring managers or panelists")
def recruiters(db: DB, _: User = CanView):
    roles = [r.value for r in Role if has_permission(db, r.value, "recruitment", "view")]
    return db.scalars(select(User).where(User.is_active.is_(True), User.role.in_(roles)).order_by(User.full_name)).all()


# ---- Jobs CRUD -------------------------------------------------------------
@router.get("/jobs", response_model=Page[JobOut])
def list_jobs(db: DB, _: User = CanView, status: str | None = Query(None, max_length=20), search: str | None = Query(None, max_length=100),
              page: int = Query(1, ge=1, le=1_000_000), page_size: int = Query(20, ge=1, le=100)):
    stmt = select(Job)
    if status:
        stmt = stmt.where(Job.status == status)
    if search:
        stmt = stmt.where(words(search, Job.title, Job.code, Job.location))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    jobs = db.scalars(stmt.order_by(Job.created_at.desc(), Job.id.desc()).offset((page - 1) * page_size).limit(page_size)).unique().all()
    return Page(items=job_outs(db, jobs), total=total, page=page, page_size=page_size)


@router.post("/jobs", response_model=JobOut, status_code=201)
def create_job(body: JobCreate, db: DB, user: User = CanCreate):
    data = body.model_dump()
    _check_refs(db, data)
    if not data.get("hiring_manager_id") and user.role == Role.MANAGER:
        data["hiring_manager_id"] = user.id
    job = Job(**data, code=_next_code(db), status=JobStatus.DRAFT, created_by_id=user.id)
    db.add(job)
    db.commit()
    return job_out(db, job)


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: int, db: DB, _: User = CanView):
    return job_out(db, get_or_404(db, Job, job_id, "Job"))


@router.patch("/jobs/{job_id}", response_model=JobOut)
def update_job(job_id: int, body: JobUpdate, db: DB, user: User = CanView):
    job = get_or_404(db, Job, job_id, "Job")
    if job.status == JobStatus.PENDING_APPROVAL:
        raise AppError("This requisition is waiting for approval. Withdraw it to make changes.", code="locked")
    if not _can_edit(db, user, job):
        raise PermissionDeniedError("You can't edit this job.")
    data = body.model_dump(exclude_unset=True)
    _check_refs(db, data)
    clearable = {"experience_max", "salary_min", "salary_max", "location", "hiring_manager_id", "department_id"}
    for k, v in data.items():
        if v is not None or k in clearable:  # None means "clear" only for optional fields
            setattr(job, k, v)
    db.commit()
    return job_out(db, job)


@router.delete("/jobs/{job_id}", response_model=Message)
def delete_job(job_id: int, db: DB, _: User = CanDelete):
    job = get_or_404(db, Job, job_id, "Job")
    if job.status not in (JobStatus.DRAFT, JobStatus.REJECTED):
        raise AppError("Only draft or rejected jobs can be deleted. Close the job instead.", code="not_deletable")
    db.delete(job)
    db.commit()
    return Message(detail="Job deleted")


@router.post("/jobs/{job_id}/submit", response_model=JobOut, summary="Send the requisition for approval (HR -> Admin)")
def submit_job(job_id: int, db: DB, user: User = CanView):
    job = get_or_404(db, Job, job_id, "Job")
    if not (job.created_by_id == user.id or can(db, user, Action.UPDATE)) or not can(db, user, Action.CREATE):
        raise PermissionDeniedError("You can't submit this requisition.")
    if job.status not in (JobStatus.DRAFT, JobStatus.REJECTED):
        raise AppError(f"This job is already {job.status.replace('_', ' ')}.", code="bad_status")
    if not job.description.strip():
        raise AppError("Add a job description before submitting.", code="missing_jd")
    req = approvals.submit(db, "requisition", requester=user, entity_type="job", entity_id=job.id,
                           title=f"Requisition {job.code}: {job.title}",
                           payload={"job": job.title, "openings": job.openings, "location": job.location or "-",
                                    "experience": f"{job.experience_min:g}+ yrs",
                                    "budget": f"{job.salary_min or '-'} - {job.salary_max or '-'} INR"})
    job.approval_request_id = req.id
    job.status = JobStatus.OPEN if req.status == ApprovalStatus.APPROVED else JobStatus.PENDING_APPROVAL
    db.commit()
    return job_out(db, job)


@router.post("/jobs/{job_id}/withdraw", response_model=JobOut, summary="Withdraw a pending requisition back to draft")
def withdraw_job(job_id: int, db: DB, user: User = CanView):
    job = get_or_404(db, Job, job_id, "Job")
    if job.status != JobStatus.PENDING_APPROVAL or not job.approval_request_id:
        raise AppError("Only requisitions waiting for approval can be withdrawn.", code="bad_status")
    approvals.cancel(db, job.approval_request_id, user)  # hook puts the job back to draft
    db.commit()
    return job_out(db, job)


@router.post("/jobs/{job_id}/status", response_model=JobOut, summary="Put an approved job on hold, reopen or close it")
def change_status(job_id: int, body: JobStatusChange, db: DB, _: User = CanUpdate):
    job = get_or_404(db, Job, job_id, "Job")
    if job.status not in (JobStatus.OPEN, JobStatus.ON_HOLD, JobStatus.CLOSED):
        raise AppError("Only approved jobs can change status this way.", code="bad_status")
    job.status = body.status
    db.commit()
    return job_out(db, job)


@router.post("/jd/generate", response_model=TextDraft, summary="Draft a job description (AI, with template fallback)")
def generate_jd(body: JDGenerateRequest, _: User = CanCreate):
    text, source = texts.generate_jd(body.model_dump())
    return TextDraft(text=text, source=source)


# ---- Applicants, screening, matching -----------------------------------------
@router.get("/jobs/{job_id}/applications", response_model=list[ApplicationOut], summary="Applicants ranked by match score")
def job_applications(job_id: int, db: DB, _: User = CanView, stage: str | None = Query(None, max_length=20)):
    get_or_404(db, Job, job_id, "Job")
    stmt = select(Application).where(Application.job_id == job_id)
    if stage:
        stmt = stmt.where(Application.stage == stage)
    apps = db.scalars(stmt).unique().all()
    apps.sort(key=lambda a: (a.score is None, -(a.score or 0), a.id))
    return application_outs(db, apps)


@router.post("/jobs/{job_id}/screen", response_model=list[ApplicationOut], summary="Score all applicants against the JD")
def screen(job_id: int, db: DB, _: User = CanUpdate):
    job = get_or_404(db, Job, job_id, "Job")
    apps = db.scalars(select(Application).where(Application.job_id == job_id)).unique().all()
    results = scoring.score_candidates(job, [a.candidate for a in apps], skill_dictionary(db))
    now = utcnow()
    for a in apps:
        r = results[a.candidate_id]
        a.score, a.score_details, a.scored_at = r.score, r.details, now
    db.commit()
    apps.sort(key=lambda a: (-(a.score or 0), a.id))
    return application_outs(db, apps)


@router.get("/jobs/{job_id}/matches", summary="Best-matching candidates from the database who aren't in this job yet")
def matches(job_id: int, db: DB, user: User = CanView, limit: int = Query(20, ge=1, le=100), min_score: float = Query(0, ge=0, le=100)):
    job = get_or_404(db, Job, job_id, "Job")
    applied = select(Application.candidate_id).where(Application.job_id == job_id)
    everyone = db.execute(select(Candidate.id, Candidate.skills, Candidate.total_experience, Candidate.location)
                          .where(Candidate.id.not_in(applied)))
    pool = db.scalars(select(Candidate).where(Candidate.id.in_(scoring.shortlist(job, everyone) or [-1]))).unique().all()
    results = scoring.score_candidates(job, pool, skill_dictionary(db))
    ranked = [c for c in sorted(pool, key=lambda c: -results[c.id].score) if results[c.id].score >= min_score][:limit]
    return [{"candidate": out, "score": results[out.id].score, "details": results[out.id].details} for out in candidate_outs(db, user, ranked)]


@router.post("/jobs/{job_id}/applications", response_model=list[ApplicationOut], status_code=201,
             summary="Add candidates to this job's pipeline (Applied)")
def add_candidates(job_id: int, body: AddCandidates, db: DB, user: User = CanUpdate):
    job = get_or_404(db, Job, job_id, "Job")
    created = []
    for cid in dict.fromkeys(body.candidate_ids):
        cand = db.get(Candidate, cid)
        if cand is None:
            raise NotFoundError(f"Candidate {cid} not found")
        if db.scalar(select(Application.id).where(Application.job_id == job_id, Application.candidate_id == cid)):
            continue
        created.append(pipeline.add_to_job(db, job, cid, user, body.note))
    if not created:
        raise ConflictError("These candidates are already in this job's pipeline.")
    results = scoring.score_candidates(job, [a.candidate for a in created], skill_dictionary(db))
    for a in created:
        a.score, a.score_details, a.scored_at = results[a.candidate_id].score, results[a.candidate_id].details, utcnow()
    db.commit()
    return application_outs(db, created)


@router.get("/jobs/{job_id}/benchmark", summary="Compare 2-4 candidates for a job side by side")
def benchmark(job_id: int, db: DB, user: User = CanView, ids: str = Query(..., max_length=100, description="Comma-separated application ids")):
    job = get_or_404(db, Job, job_id, "Job")
    try:
        app_ids = list(dict.fromkeys(int(x) for x in ids.split(",") if x.strip()))
    except ValueError as exc:
        raise AppError("ids must be numbers", code="bad_ids") from exc
    if not 2 <= len(app_ids) <= 4:
        raise AppError("Pick between 2 and 4 candidates to compare.", code="bad_count")
    apps = db.scalars(select(Application).where(Application.id.in_(app_ids), Application.job_id == job_id)).unique().all()
    if len(apps) != len(app_ids):
        raise NotFoundError("Some applications were not found for this job")
    sensitive = can(db, user, Action.VIEW_SENSITIVE)
    budget_max = job.salary_max or job.salary_min
    rows = []
    for a in sorted(apps, key=lambda x: -(x.score or 0)):
        c = a.candidate
        have = {s.lower() for s in (c.skills or [])}
        fb = db.scalars(select(InterviewFeedback).join(Interview).where(Interview.application_id == a.id)).all()
        recs = {}
        for f in fb:
            recs[f.recommendation] = recs.get(f.recommendation, 0) + 1
        salary = c.expected_salary
        budget = None
        if salary and budget_max and sensitive:  # the difference would give the salary away
            diff = round((salary - budget_max) / budget_max * 100, 1)
            budget = {"within": salary <= budget_max, "diff_percent": diff}
        rows.append({
            "application_id": a.id, "candidate_id": c.id, "name": c.full_name, "stage": a.stage, "score": a.score,
            "reasons": (a.score_details or {}).get("reasons", []),
            "skills_matched": [s for s in job.skills_required if s.lower() in have],
            "skills_missing": [s for s in job.skills_required if s.lower() not in have],
            "skills_other": [s for s in (c.skills or []) if s.lower() not in {x.lower() for x in job.skills_required}][:8],
            "experience": c.total_experience, "location": c.location, "notice_period_days": c.notice_period_days,
            "expected_salary": salary if sensitive else None, "budget": budget,
            "feedback_avg": feedback_avg(db, a.id), "feedback_count": len(fb), "recommendations": recs,
        })
    return {"job": {"id": job.id, "title": job.title, "skills_required": job.skills_required, "experience_min": job.experience_min,
                    "salary_min": job.salary_min if sensitive else None, "salary_max": job.salary_max if sensitive else None},
            "salary_visible": sensitive, "candidates": rows}


# ---- Panel coordination -----------------------------------------------------
@router.get("/jobs/{job_id}/panel", response_model=list[PanelMemberOut])
def get_panel(job_id: int, db: DB, _: User = CanView):
    return get_or_404(db, Job, job_id, "Job").panel


@router.post("/jobs/{job_id}/panel", response_model=PanelMemberOut, status_code=201)
def add_panel_member(job_id: int, body: PanelMemberIn, db: DB, _: User = CanUpdate):
    get_or_404(db, Job, job_id, "Job")
    member = get_or_404(db, User, body.user_id, "User")
    if not has_permission(db, member.role, "recruitment", "view"):
        raise AppError("This user has no access to recruitment, so can't be on a panel.", code="no_access")
    if db.scalar(select(JobPanelMember.id).where(JobPanelMember.job_id == job_id, JobPanelMember.user_id == body.user_id)):
        raise ConflictError("Already on this panel.")
    pm = JobPanelMember(job_id=job_id, **body.model_dump())
    db.add(pm)
    db.commit()
    db.refresh(pm)
    return pm


@router.patch("/panel/{member_id}", response_model=PanelMemberOut, summary="Update panel role or availability notes")
def update_panel_member(member_id: int, body: PanelMemberUpdate, db: DB, user: User = CanView):
    pm = get_or_404(db, JobPanelMember, member_id, "Panel member")
    # Panelists may edit their own availability notes; others need update permission.
    if not (can(db, user, Action.UPDATE) or (pm.user_id == user.id and can(db, user, Action.VIEW) and body.panel_role is None)):
        raise PermissionDeniedError("You can only update your own availability.")
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(pm, k, v)
    db.commit()
    return pm


@router.delete("/panel/{member_id}", response_model=Message)
def remove_panel_member(member_id: int, db: DB, _: User = CanUpdate):
    db.delete(get_or_404(db, JobPanelMember, member_id, "Panel member"))
    db.commit()
    return Message(detail="Removed from panel")


__all__ = ["router", "Stage"]
