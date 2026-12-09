"""Employee induction (2.7): sessions, joiners invited (with a calendar file), attendance."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from sqlalchemy import or_, select

from app.api.deps import DB
from app.api.routes.onboarding.common import (
    CanCreate, CanDelete, CanUpdate, CanView, can, get_joiner, get_or_404, scoped, session_out,
)
from app.core.config import settings
from app.core.errors import AppError
from app.core.permissions import Action
from app.db.base import utcnow
from app.models.onboarding import InductionAttendance, InductionSession, Onboarding, OnboardingStatus
from app.models.user import User
from app.schemas.common import Message
from app.schemas.onboarding import AttendanceMark, AttendeesIn, SessionIn, SessionOut, SessionUpdate
from app.services import notifications
from app.services.recruitment import ics
from app.services.recruitment.scheduling import as_utc

router = APIRouter(prefix="/onboarding/induction")


def _local(dt) -> str:
    local = as_utc(dt).astimezone(ZoneInfo(settings.interview_timezone))
    return local.strftime("%a %d %b %Y, %I:%M %p ") + local.tzname()


def _invite(db, s: InductionSession, joiners: list[Onboarding], actor: User) -> None:
    """Email each joiner an .ics invite; notify the facilitator and joiners who already have a login."""
    for onb in joiners:
        if onb.email:
            invite = ics.build_invite(uid=f"{s.ics_uid}-{onb.id}", sequence=0, start=as_utc(s.starts_at), end=as_utc(s.ends_at),
                                      summary=f"Induction: {s.title}", description=s.description or s.title,
                                      location=s.location or settings.company_address, organizer_email=settings.smtp_from_email,
                                      organizer_name=actor.full_name, attendees=[(onb.full_name, onb.email)])
            body = (f"Dear {onb.full_name.split()[0]},\n\nYou are invited to the induction session \"{s.title}\" on {_local(s.starts_at)}"
                    f"{f' at {s.location}' if s.location else ''}.\n\nThe calendar invite is attached.\n\nRegards,\n{actor.full_name}\n{settings.company_name}")
            notifications.queue_email(db, notifications.Email(
                to=onb.email, subject=f"Induction: {s.title}", text=body, html=notifications.render_email_html(f"Induction: {s.title}", body, None),
                attachments=(notifications.Attachment("induction.ics", invite.encode("utf-8"), "text/calendar; method=REQUEST"),)))
    targets = {o.user_id for o in joiners if o.user_id}
    if s.facilitator_id:
        targets.add(s.facilitator_id)
    targets.discard(actor.id)
    notifications.notify(db, targets, f"Induction: {s.title}", f"{_local(s.starts_at)} · {len(joiners)} joiner(s)",
                         link="/onboarding/induction", category="info")


def _add(db, user: User, s: InductionSession, ids: list[int]) -> list[Onboarding]:
    added = []
    present = {a.onboarding_id for a in s.attendance}
    for oid in dict.fromkeys(ids):
        onb = get_joiner(db, user, oid)
        if onb.status != OnboardingStatus.IN_PROGRESS:
            raise AppError(f"{onb.full_name}'s onboarding is {onb.status.replace('_', ' ')}.", code="not_in_progress")
        if oid in present:
            continue
        s.attendance.append(InductionAttendance(onboarding_id=oid))
        added.append(onb)
    return added


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(db: DB, user: User = CanView, upcoming: bool = Query(False)):
    """HR and the facilitator see everyone; managers see the sessions of their joiners, with only those joiners listed."""
    stmt = select(InductionSession)
    if upcoming:
        stmt = stmt.where(InductionSession.ends_at >= utcnow())
    mine: set[int] | None = None
    if not can(db, user, Action.UPDATE):
        mine = set(db.scalars(scoped(db, user, select(Onboarding.id))))
        stmt = stmt.where(or_(InductionSession.facilitator_id == user.id, InductionSession.id.in_(
            select(InductionAttendance.session_id).where(InductionAttendance.onboarding_id.in_(mine or {-1})))))
    rows = db.scalars(stmt.order_by(InductionSession.starts_at.desc()).limit(300)).unique()
    return [session_out(s, None if s.facilitator_id == user.id else mine) for s in rows]


def _check_time(start: datetime) -> None:
    if not -366 <= (start - utcnow()).days <= 366:
        raise AppError("Choose a date within a year of today.", code="bad_date")


@router.post("/sessions", response_model=SessionOut, status_code=201)
def create_session(body: SessionIn, db: DB, user: User = CanCreate):
    if body.facilitator_id and not db.get(User, body.facilitator_id):
        raise AppError("Facilitator not found", code="invalid_reference")
    start = as_utc(body.starts_at)
    _check_time(start)
    s = InductionSession(title=body.title, description=body.description, starts_at=start, ends_at=start + timedelta(minutes=body.duration_minutes),
                         location=body.location, facilitator_id=body.facilitator_id, ics_uid=f"{uuid.uuid4()}@hrms-induction",
                         created_by_id=user.id)
    db.add(s)
    db.flush()
    added = _add(db, user, s, body.onboarding_ids)
    if body.send_invites:
        _invite(db, s, added, user)
    db.commit()
    db.refresh(s)
    return session_out(s)


@router.patch("/sessions/{session_id}", response_model=SessionOut)
def update_session(session_id: int, body: SessionUpdate, db: DB, _: User = CanUpdate):
    s = get_or_404(db, InductionSession, session_id, "Session")
    data = body.model_dump(exclude_unset=True)
    minutes = data.pop("duration_minutes", None) or int((as_utc(s.ends_at) - as_utc(s.starts_at)).total_seconds() // 60)
    if data.get("facilitator_id") and not db.get(User, data["facilitator_id"]):
        raise AppError("Facilitator not found", code="invalid_reference")
    if data.get("starts_at"):
        data["starts_at"] = as_utc(data["starts_at"])
        _check_time(data["starts_at"])
    for k, v in data.items():
        if v is not None or k in ("location", "facilitator_id"):
            setattr(s, k, v)
    s.ends_at = as_utc(s.starts_at) + timedelta(minutes=minutes)
    db.commit()
    db.refresh(s)
    return session_out(s)


@router.delete("/sessions/{session_id}", response_model=Message)
def delete_session(session_id: int, db: DB, _: User = CanDelete):
    s = get_or_404(db, InductionSession, session_id, "Session")
    if any(a.attended is not None for a in s.attendance):
        raise AppError("Attendance is already marked for this session, so it can't be deleted.", code="has_attendance")
    db.delete(s)
    db.commit()
    return Message(detail="Session deleted")


@router.post("/sessions/{session_id}/attendees", response_model=SessionOut, summary="Add joiners (and email them an invite)")
def add_attendees(session_id: int, body: AttendeesIn, db: DB, user: User = CanUpdate):
    s = get_or_404(db, InductionSession, session_id, "Session")
    added = _add(db, user, s, body.onboarding_ids)
    if body.send_invites and added:
        _invite(db, s, added, user)
    db.commit()
    db.refresh(s)
    return session_out(s)


@router.delete("/sessions/{session_id}/attendees/{onboarding_id}", response_model=SessionOut)
def remove_attendee(session_id: int, onboarding_id: int, db: DB, _: User = CanUpdate):
    s = get_or_404(db, InductionSession, session_id, "Session")
    row = next((a for a in s.attendance if a.onboarding_id == onboarding_id), None)
    if row is None:
        raise AppError("This joiner is not in the session.", code="not_attendee")
    s.attendance.remove(row)
    db.commit()
    db.refresh(s)
    return session_out(s)


@router.post("/sessions/{session_id}/attendance", response_model=SessionOut, summary="Mark a joiner present or absent")
def mark_attendance(session_id: int, body: AttendanceMark, db: DB, user: User = CanUpdate):
    s = get_or_404(db, InductionSession, session_id, "Session")
    row = next((a for a in s.attendance if a.onboarding_id == body.onboarding_id), None)
    if row is None:
        raise AppError("Add the joiner to this session first.", code="not_attendee")
    if body.attended and as_utc(s.starts_at) > utcnow() + timedelta(hours=12):
        raise AppError("This session hasn't happened yet.", code="future_session")
    row.attended, row.marked_at, row.marked_by_id = body.attended, utcnow(), user.id
    db.commit()
    db.refresh(s)
    return session_out(s)
