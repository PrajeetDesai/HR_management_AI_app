"""Pipeline (applications): board data, stage moves with history, follow-up emails."""
from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.orm import defer, joinedload, lazyload

from app.api.deps import DB
from app.api.routes.recruitment.common import CanUpdate, CanView, application_out, application_outs, get_or_404
from app.core.errors import AppError, NotFoundError
from app.models.recruitment import Application, Candidate, CommunicationLog, Interview, InterviewStatus, Job, Stage
from app.models.user import User
from app.schemas.recruitment import ApplicationCard, ApplicationOut, CommunicationOut, EmailDraftOut, EmailDraftRequest, EmailSend, StageMove
from app.services import notifications
from app.services.paging import count
from app.services.recruitment import pipeline, texts
from app.services.recruitment.scheduling import as_utc

router = APIRouter()
MAX_CARDS = 500  # a board with more cards is unusable: choose a job


@router.get("/pipeline", summary="All applications for the board (optionally one job)")
def board(db: DB, _: User = CanView, job_id: int | None = None):
    stmt = select(Application).join(Job)
    if job_id:
        stmt = stmt.where(Application.job_id == job_id)
    else:
        stmt = stmt.where(Job.status.in_(["open", "on_hold"]))
    light = (lazyload(Application.history), defer(Application.score_details), joinedload(Application.candidate).options(
        lazyload(Candidate.vendor), defer(Candidate.resume_text), defer(Candidate.expected_salary), defer(Candidate.current_salary)))
    apps = db.scalars(stmt.options(*light).order_by(Application.score.desc().nulls_last(), Application.id).limit(MAX_CARDS)).unique().all()
    return {
        "stages": [{"id": s.value, "label": pipeline.STAGE_LABELS[s]} for s in pipeline.STAGE_LABELS],
        "applications": application_outs(db, apps, ApplicationCard),
        "total": count(db, stmt.with_only_columns(Application.id)) if len(apps) == MAX_CARDS else len(apps),
    }


@router.get("/applications/{application_id}", response_model=ApplicationOut)
def get_application(application_id: int, db: DB, _: User = CanView):
    return application_out(db, get_or_404(db, Application, application_id, "Application"))


@router.post("/applications/{application_id}/move", response_model=ApplicationOut,
             summary="Move to another stage (always a human action; recorded in history)")
def move(application_id: int, body: StageMove, db: DB, user: User = CanUpdate):
    app = get_or_404(db, Application, application_id, "Application")
    pipeline.move(db, app, body.stage, user, note=body.note, reason=body.reason)
    db.commit()
    db.refresh(app)
    return application_out(db, app)


# ---- Follow-up communication (1.11) ------------------------------------------
def _email_values(db, app: Application, user: User, interview: Interview | None) -> dict:
    from zoneinfo import ZoneInfo

    from app.core.config import settings

    values = {
        "candidate_first_name": app.candidate.full_name.split()[0], "candidate_name": app.candidate.full_name,
        "job_title": app.job.title, "company": settings.company_name, "sender_name": user.full_name,
        "stage_label": pipeline.STAGE_LABELS[Stage(app.stage)],
    }
    if interview is None:
        interview = db.scalar(select(Interview).where(Interview.application_id == app.id, Interview.status == InterviewStatus.SCHEDULED)
                              .order_by(Interview.starts_at))
    if interview:
        local = as_utc(interview.starts_at).astimezone(ZoneInfo(settings.interview_timezone))
        values.update({
            "round_name": interview.round_name,
            "interview_time": local.strftime("%A %d %B %Y, %I:%M %p ") + local.tzname(),
            "interview_mode": {"video": "Video call", "in_person": "In person", "phone": "Phone"}.get(interview.mode, interview.mode),
            "interview_location_suffix": f" - {interview.location}" if interview.location else "",
        })
    return values


@router.post("/applications/{application_id}/draft-email", response_model=EmailDraftOut,
             summary="Draft a follow-up email (AI, with template fallback). Nothing is sent.")
def draft_email(application_id: int, body: EmailDraftRequest, db: DB, user: User = CanUpdate):
    app = get_or_404(db, Application, application_id, "Application")
    interview = get_or_404(db, Interview, body.interview_id, "Interview") if body.interview_id else None
    if interview and interview.application_id != app.id:
        raise NotFoundError("Interview not found")
    kind = body.kind
    values = _email_values(db, app, user, interview)
    if kind in ("reminder", "interview_invite") and "interview_time" not in values:
        if kind == "interview_invite":
            raise AppError("Schedule an interview first - the invite is sent from the scheduling form.", code="no_interview")
        kind = "general_reminder"
    subject, text, source = texts.draft_email(kind, values, use_ai=body.use_ai)
    return EmailDraftOut(subject=subject, body=text, source=source)


@router.post("/applications/{application_id}/send-email", response_model=CommunicationOut, status_code=201,
             summary="Send an email HR has reviewed")
def send_email(application_id: int, body: EmailSend, db: DB, user: User = CanUpdate):
    app = get_or_404(db, Application, application_id, "Application")
    to = app.candidate.email
    if not to:
        raise AppError("This candidate has no email address.", code="no_email")
    notifications.queue_email(db, notifications.Email(to=to, subject=body.subject, text=body.body,
                                                      html=notifications.render_email_html(body.subject, body.body, None)))
    log = CommunicationLog(candidate_id=app.candidate_id, application_id=app.id, kind=body.kind, subject=body.subject,
                           body=body.body, ai_drafted=body.ai_drafted, sent_by_id=user.id)
    db.add(log)
    db.commit()
    db.refresh(log)
    return log
