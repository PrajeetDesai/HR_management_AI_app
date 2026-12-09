"""
Interview scheduling: clash detection and free-slot suggestions.

A clash is any *scheduled* interview already in HRMS that overlaps the new
slot and involves the same candidate or any of the same panel members.
Optional external calendars (Google / Microsoft) add their busy times when
configured - see calendars.py.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.recruitment import Application, Interview, InterviewPanelist, InterviewStatus
from app.models.user import User


def as_utc(dt: datetime) -> datetime:
    """Naive datetimes (SQLite) are stored as UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def find_clashes(db: Session, start: datetime, end: datetime, *, panel_user_ids: list[int], candidate_id: int | None,
                 exclude_interview_id: int | None = None) -> list[dict]:
    start, end = as_utc(start), as_utc(end)
    stmt = (select(Interview).join(Application, Interview.application_id == Application.id)
            .where(Interview.status == InterviewStatus.SCHEDULED, Interview.starts_at < end, Interview.ends_at > start))
    if exclude_interview_id:
        stmt = stmt.where(Interview.id != exclude_interview_id)
    clashes = []
    panel = set(panel_user_ids)
    for iv in db.scalars(stmt).unique():
        who = []
        if candidate_id and iv.application.candidate_id == candidate_id:
            who.append(f"candidate {iv.application.candidate.full_name}")
        for p in iv.panelists:
            if p.user_id in panel:
                who.append(p.user.full_name)
        if who:
            clashes.append({
                "interview_id": iv.id,
                "starts_at": as_utc(iv.starts_at).isoformat(),
                "ends_at": as_utc(iv.ends_at).isoformat(),
                "title": f"{iv.round_name} - {iv.application.candidate.full_name} ({iv.application.job.title})",
                "who": who,
            })
    return clashes


def _busy_intervals(db: Session, user_ids: list[int], candidate_id: int | None, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    stmt = (select(Interview).join(Application, Interview.application_id == Application.id)
            .where(Interview.status == InterviewStatus.SCHEDULED, Interview.starts_at < end, Interview.ends_at > start))
    busy = []
    for iv in db.scalars(stmt).unique():
        if (candidate_id and iv.application.candidate_id == candidate_id) or {p.user_id for p in iv.panelists} & set(user_ids):
            busy.append((as_utc(iv.starts_at), as_utc(iv.ends_at)))
    return busy


def suggest_slots(db: Session, *, panel_user_ids: list[int], candidate_id: int | None, duration_minutes: int = 60,
                  days: int = 7, count: int = 6, after: datetime | None = None,
                  extra_busy: list[tuple[datetime, datetime]] | None = None) -> list[dict]:
    """Next free slots within working hours (weekdays) for the panel and candidate."""
    tz = ZoneInfo(settings.interview_timezone)
    now = as_utc(after or datetime.now(timezone.utc)) + timedelta(hours=1)
    horizon = now + timedelta(days=days + 3)
    busy = _busy_intervals(db, panel_user_ids, candidate_id, now, horizon) + [(as_utc(s), as_utc(e)) for s, e in (extra_busy or [])]
    day_start = time.fromisoformat(settings.interview_day_start)
    day_end = time.fromisoformat(settings.interview_day_end)
    length = timedelta(minutes=duration_minutes)
    slots: list[dict] = []
    local = now.astimezone(tz)
    # first half-hour boundary after `now`
    cursor = local.replace(minute=0 if local.minute == 0 else 30 if local.minute <= 30 else 0, second=0, microsecond=0)
    if local.minute > 30:
        cursor += timedelta(hours=1)
    while cursor.astimezone(timezone.utc) < horizon and len(slots) < count:
        start_ok = cursor.weekday() < 5 and cursor.time() >= day_start and (cursor + length).time() <= day_end and (cursor + length).date() == cursor.date()
        if start_ok:
            s, e = cursor.astimezone(timezone.utc), (cursor + length).astimezone(timezone.utc)
            if not any(bs < e and be > s for bs, be in busy):
                slots.append({"starts_at": s.isoformat(), "ends_at": e.isoformat()})
                cursor += length
                continue
        cursor += timedelta(minutes=30)
    return slots


def panel_emails(db: Session, user_ids: list[int]) -> list[str]:
    return [u.email for u in db.scalars(select(User).where(User.id.in_(user_ids or [-1])))]


__all__ = ["as_utc", "find_clashes", "suggest_slots", "panel_emails", "InterviewPanelist"]
