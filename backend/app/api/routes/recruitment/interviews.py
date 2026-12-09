"""Interview scheduling (clash check, slot suggestions, .ics invites) and feedback collection."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from fastapi.responses import Response
from sqlalchemy import select

from app.api.deps import DB
from app.api.routes.recruitment.common import (
    CanCreate, CanView, can, get_or_404, interview_out, involved_applications, is_recruiter, works_on_application, works_on_job,
)
from app.core.config import settings
from app.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action
from app.models.recruitment import (
    Application, CommunicationLog, Interview, InterviewFeedback, InterviewPanelist, InterviewStatus, Stage,
)
from app.models.user import User
from app.schemas.recruitment import FeedbackIn, FeedbackOut, InterviewCheck, InterviewIn, InterviewOut, InterviewUpdate
from app.services import notifications
from app.services.permissions import has_permission
from app.services.recruitment import calendars, ics, pipeline, texts
from app.services.recruitment.scheduling import as_utc, find_clashes, suggest_slots

router = APIRouter()
MODES = {"video": "Video call", "in_person": "In person", "phone": "Phone"}


def _may_schedule(db, user: User, app: Application) -> None:
    if not works_on_job(db, user, app.job):
        raise PermissionDeniedError("Interviews are arranged by HR, the hiring manager and the job's panel.")


def _visible(db, user: User, interview_id: int) -> Interview:
    iv = get_or_404(db, Interview, interview_id, "Interview")
    if not works_on_application(db, user, iv.application_id):
        raise NotFoundError("Interview not found")
    return iv


def _panel(db, ids: list[int]) -> list[User]:
    users = db.scalars(select(User).where(User.id.in_(ids or [-1]), User.is_active.is_(True))).all()
    if len(users) != len(set(ids)):
        raise AppError("Some panel members were not found or are inactive.", code="invalid_panel")
    for u in users:
        if not has_permission(db, u.role, "recruitment", "view"):
            raise AppError(f"{u.full_name} has no access to recruitment, so can't be on the panel.", code="invalid_panel")
    return users


def _local(dt: datetime) -> str:
    local = as_utc(dt).astimezone(ZoneInfo(settings.interview_timezone))
    return local.strftime("%a %d %b %Y, %I:%M %p ") + local.tzname()


def _invite(db, iv: Interview, user: User, method: str = "REQUEST") -> None:
    """Email the candidate (+ panel in Cc) with an .ics invite; log it; notify the panel in-app."""
    app = iv.application
    panel = [p.user for p in iv.panelists]
    cand = app.candidate
    summary = f"Interview: {cand.full_name} - {app.job.title} ({iv.round_name})"
    desc = f"{iv.round_name} interview for {app.job.title} at {settings.company_name}.\nMode: {MODES.get(iv.mode, iv.mode)}"
    if iv.location:
        desc += f"\nWhere: {iv.location}"
    attendees = [(cand.full_name, cand.email)] if cand.email else []
    attendees += [(u.full_name, u.email) for u in panel]
    invite = ics.build_invite(uid=iv.ics_uid, sequence=iv.ics_sequence, start=as_utc(iv.starts_at), end=as_utc(iv.ends_at),
                              summary=summary, description=desc, location=iv.location or MODES.get(iv.mode, iv.mode),
                              organizer_email=settings.smtp_from_email, organizer_name=user.full_name, attendees=attendees,
                              method=method)
    att = (notifications.Attachment("interview.ics", invite.encode("utf-8"), f"text/calendar; method={method}"),)
    if method == "CANCEL":
        subject = f"Cancelled: {app.job.title} interview ({iv.round_name})"
        body = f"Dear {cand.full_name.split()[0]},\n\nThe {iv.round_name} interview on {_local(iv.starts_at)} has been cancelled. We will contact you about next steps.\n\nRegards,\n{user.full_name}\n{settings.company_name}"
    else:
        values = {"candidate_first_name": cand.full_name.split()[0], "job_title": app.job.title, "company": settings.company_name,
                  "sender_name": user.full_name, "round_name": iv.round_name, "interview_time": _local(iv.starts_at),
                  "interview_mode": MODES.get(iv.mode, iv.mode), "interview_location_suffix": f" - {iv.location}" if iv.location else ""}
        subject, body = (texts.fill(t, values) for t in texts.TEMPLATES["interview_invite"])
    if cand.email:
        notifications.queue_email(db, notifications.Email(to=cand.email, subject=subject, text=body, attachments=att,
                                                          cc=tuple(u.email for u in panel),
                                                          html=notifications.render_email_html(subject, body, None)))
        db.add(CommunicationLog(candidate_id=cand.id, application_id=app.id, kind="interview_invite", subject=subject,
                                body=body, sent_by_id=user.id))
    notifications.notify(db, {u.id for u in panel} - {user.id}, subject, f"{cand.full_name} · {_local(iv.starts_at)}",
                         link=f"/recruitment/candidates/{cand.id}", category="info", email=not cand.email)


def _check_time(start: datetime) -> None:
    now = datetime.now(timezone.utc)
    if start < now - timedelta(minutes=5):
        raise AppError("Pick a time in the future.", code="past_time")
    if start > now + timedelta(days=366):
        raise AppError("Pick a time within the next year.", code="too_far")


@router.get("/interviews", response_model=list[InterviewOut])
def list_interviews(db: DB, user: User = CanView, job_id: int | None = None, candidate_id: int | None = None,
                    mine: bool = False, upcoming: bool = False):
    stmt = select(Interview).join(Application, Interview.application_id == Application.id)
    if not is_recruiter(db, user):
        stmt = stmt.where(Application.id.in_(involved_applications(user)))
    if job_id:
        stmt = stmt.where(Application.job_id == job_id)
    if candidate_id:
        stmt = stmt.where(Application.candidate_id == candidate_id)
    if mine:
        stmt = stmt.where(Interview.id.in_(select(InterviewPanelist.interview_id).where(InterviewPanelist.user_id == user.id)))
    if upcoming:
        stmt = stmt.where(Interview.status == InterviewStatus.SCHEDULED, Interview.ends_at >= datetime.now(timezone.utc))
    rows = db.scalars(stmt.order_by(Interview.starts_at.desc()).limit(200)).unique().all()  # the newest, shown oldest first
    return [interview_out(db, user, iv) for iv in reversed(rows)]


@router.post("/interviews/check", summary="Check clashes in HRMS (and connected calendars, if configured)")
def check(body: InterviewCheck, db: DB, user: User = CanCreate):
    app = get_or_404(db, Application, body.application_id, "Application")
    _may_schedule(db, user, app)
    start = as_utc(body.starts_at)
    end = start + timedelta(minutes=body.duration_minutes)
    panel = _panel(db, body.panel_user_ids) if body.panel_user_ids else []
    clashes = find_clashes(db, start, end, panel_user_ids=body.panel_user_ids, candidate_id=app.candidate_id,
                           exclude_interview_id=body.exclude_interview_id)
    ext = calendars.external_busy([u.email for u in panel], start, end)
    return {"clashes": clashes, "external_clashes": calendars.clashes_from_busy(ext["busy"], start, end),
            "calendars_checked": ext["checked"], "warnings": ext["warnings"], "local_time": _local(start)}


@router.get("/interviews/suggest", summary="Next free slots for the panel and candidate")
def suggest(db: DB, user: User = CanCreate, application_id: int = Query(...), panel: str = Query("", max_length=200),
            duration_minutes: int = Query(60, ge=15, le=480)):
    app = get_or_404(db, Application, application_id, "Application")
    _may_schedule(db, user, app)
    ids = [int(x) for x in panel.split(",") if x.strip().isdecimal()][:10]
    users = _panel(db, ids) if ids else []
    now = datetime.now(timezone.utc)
    ext = calendars.external_busy([u.email for u in users], now, now + timedelta(days=10))
    extra = [span for spans in ext["busy"].values() for span in spans]
    slots = suggest_slots(db, panel_user_ids=ids, candidate_id=app.candidate_id, duration_minutes=duration_minutes, extra_busy=extra)
    return {"slots": [{**s, "label": _local(datetime.fromisoformat(s["starts_at"]))} for s in slots],
            "calendars_checked": ext["checked"], "warnings": ext["warnings"]}


@router.post("/interviews", response_model=InterviewOut, status_code=201, summary="Schedule an interview (blocks on clashes)")
def schedule(body: InterviewIn, db: DB, user: User = CanCreate):
    app = get_or_404(db, Application, body.application_id, "Application")
    _may_schedule(db, user, app)
    if app.stage in (Stage.REJECTED, Stage.JOINED):
        raise AppError("Reopen this application before scheduling an interview.", code="bad_stage")
    panel = _panel(db, body.panel_user_ids)
    start = as_utc(body.starts_at)
    end = start + timedelta(minutes=body.duration_minutes)
    _check_time(start)
    clashes = find_clashes(db, start, end, panel_user_ids=body.panel_user_ids, candidate_id=app.candidate_id)
    if clashes:
        raise ConflictError("This slot clashes with another interview: " + "; ".join(f"{c['title']} ({', '.join(c['who'])})" for c in clashes))
    iv = Interview(application_id=app.id, round_name=body.round_name, starts_at=start, ends_at=end, mode=body.mode,
                   location=body.location, notes=body.notes, organizer_id=user.id, ics_uid=f"{uuid.uuid4()}@hrms")
    iv.panelists = [InterviewPanelist(user_id=u.id) for u in panel]
    db.add(iv)
    db.flush()
    if app.stage in (Stage.APPLIED, Stage.SCREENED) and can(db, user, Action.UPDATE):
        pipeline.move(db, app, Stage.INTERVIEW, user, note=f"{body.round_name} scheduled")
    if body.send_invite:
        _invite(db, iv, user)
    db.commit()
    db.refresh(iv)
    return interview_out(db, user, iv)


@router.patch("/interviews/{interview_id}", response_model=InterviewOut, summary="Reschedule, complete or cancel")
def update_interview(interview_id: int, body: InterviewUpdate, db: DB, user: User = CanCreate):
    iv = _visible(db, user, interview_id)
    if iv.organizer_id != user.id:
        _may_schedule(db, user, iv.application)
    data = body.model_dump(exclude_unset=True)
    resend = None
    if "starts_at" in data or "duration_minutes" in data:
        if iv.status != InterviewStatus.SCHEDULED:
            raise AppError("Only scheduled interviews can be moved.", code="bad_status")
        start = as_utc(data.get("starts_at") or iv.starts_at)
        if data.get("starts_at"):
            _check_time(start)
        minutes = data.get("duration_minutes") or int((as_utc(iv.ends_at) - as_utc(iv.starts_at)).total_seconds() // 60)
        end = start + timedelta(minutes=minutes)
        clashes = find_clashes(db, start, end, panel_user_ids=[p.user_id for p in iv.panelists],
                               candidate_id=iv.application.candidate_id, exclude_interview_id=iv.id)
        if clashes:
            raise ConflictError("The new time clashes with: " + "; ".join(c["title"] for c in clashes))
        iv.starts_at, iv.ends_at = start, end
        iv.ics_sequence += 1
        resend = "REQUEST"
    if "location" in data:
        iv.location = data["location"]
    if "notes" in data:
        iv.notes = data["notes"]
    if data.get("status"):
        if data["status"] == InterviewStatus.CANCELLED and iv.status == InterviewStatus.SCHEDULED:
            iv.ics_sequence += 1
            resend = "CANCEL"
        iv.status = data["status"]
    db.flush()
    if resend and body.send_invite:
        _invite(db, iv, user, method=resend)
    db.commit()
    db.refresh(iv)
    return interview_out(db, user, iv)


@router.get("/interviews/{interview_id}/ics", summary="Download the calendar invite")
def download_ics(interview_id: int, db: DB, user: User = CanView):
    iv = _visible(db, user, interview_id)
    app = iv.application
    body = ics.build_invite(uid=iv.ics_uid, sequence=iv.ics_sequence, start=as_utc(iv.starts_at), end=as_utc(iv.ends_at),
                            summary=f"Interview: {app.candidate.full_name} - {app.job.title} ({iv.round_name})",
                            description=f"{iv.round_name} for {app.job.title}", location=iv.location or MODES.get(iv.mode, iv.mode),
                            organizer_email=settings.smtp_from_email, organizer_name=settings.company_name,
                            attendees=[(p.user.full_name, p.user.email) for p in iv.panelists],
                            method="CANCEL" if iv.status == InterviewStatus.CANCELLED else "REQUEST")
    return Response(body, media_type="text/calendar", headers={"Content-Disposition": f'attachment; filename="interview-{iv.id}.ics"'})


# ---- Feedback (1.7) -------------------------------------------------------------
@router.get("/interviews/{interview_id}/feedback", response_model=list[FeedbackOut])
def list_feedback(interview_id: int, db: DB, user: User = CanView):
    return _visible(db, user, interview_id).feedback


@router.post("/interviews/{interview_id}/feedback", response_model=FeedbackOut, status_code=201,
             summary="Submit (or update) your feedback for an interview")
def submit_feedback(interview_id: int, body: FeedbackIn, db: DB, user: User = CanView):
    iv = get_or_404(db, Interview, interview_id, "Interview")
    is_panelist = user.id in {p.user_id for p in iv.panelists}
    if not (can(db, user, Action.VIEW) and (is_panelist or can(db, user, Action.UPDATE))):
        raise PermissionDeniedError("Only the interview panel (or HR) can give feedback.")
    if iv.status == InterviewStatus.CANCELLED:
        raise AppError("This interview was cancelled.", code="cancelled")
    ratings = {k: int(v) for k, v in body.ratings.items()}
    overall = round(sum(ratings.values()) / len(ratings), 2)
    fb = db.scalar(select(InterviewFeedback).where(InterviewFeedback.interview_id == iv.id, InterviewFeedback.reviewer_id == user.id))
    if fb is None:
        fb = InterviewFeedback(interview_id=iv.id, reviewer_id=user.id, ratings=ratings, overall=overall,
                               recommendation=body.recommendation, comments=body.comments)
        db.add(fb)
    else:
        fb.ratings, fb.overall, fb.recommendation, fb.comments = ratings, overall, body.recommendation, body.comments
    if iv.status == InterviewStatus.SCHEDULED and as_utc(iv.starts_at) <= datetime.now(timezone.utc):
        iv.status = InterviewStatus.COMPLETED
    db.commit()
    db.refresh(fb)
    return fb
