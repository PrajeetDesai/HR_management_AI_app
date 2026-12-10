"""Attendance (3.1), biometric import (3.2), roster (3.4) and overtime validation (3.7)."""
from __future__ import annotations

import json
from datetime import date, time, timedelta

from fastapi import APIRouter, File, Form, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, func, or_, select

from app.api.deps import DB, UPLOAD_BODY
from app.api.routes.payroll.common import (
    CanApprove, CanUpdate, CanView, can, can_decide_for, check_employee, emp_mini, month_range, name_search, scope,
)
from app.core.encryption import mask_tail
from app.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action
from app.db.base import utcnow
from app.models.employee import Employee, EmployeeStatus
from app.models.payroll import AttendanceDay, DayStatus, OvertimeEntry, PayProfile, RequestStatus, Shift, ShiftAssignment
from app.models.user import User
from app.schemas.common import LongText, Message, SafeStr
from app.services import audit, documents
from app.services.payroll import attendance as svc

router = APIRouter(prefix="/attendance", tags=["Attendance"])


def day_out(a: AttendanceDay) -> dict:
    return {"id": a.id, "employee": emp_mini(a.employee), "day": a.day, "status": a.status, "first_in": a.first_in, "last_out": a.last_out,
            "worked_minutes": a.worked_minutes, "late_minutes": a.late_minutes, "flags": a.flags or [], "note": a.note}


def has_flag(flag: str):
    return cast(AttendanceDay.flags, String).like(f'%"{flag}"%')  # flags is a JSON list of words


@router.get("/daily", summary="Attendance for one day (scoped: self / reporting line / everyone)")
def daily(db: DB, user: User = CanView, day: date | None = None, flag: str | None = Query(None, pattern="^[a-z_]{1,20}$"),
          search: str | None = Query(None, max_length=80), page: int = Query(1, ge=1, le=100_000), page_size: int = Query(50, ge=1, le=100)):
    day = day or date.today()
    ids = scope(db, user)
    cond = [AttendanceDay.day == day] + ([] if ids is None else [AttendanceDay.employee_id.in_(ids or {-1})])
    # The summary covers the whole day; the flag and search only narrow the list.
    summary = {k: 0 for k in ("present", "half_day", "absent", "leave", "late", "missing_punch")}
    summary.update(dict(db.execute(select(AttendanceDay.status, func.count()).where(*cond).group_by(AttendanceDay.status)).all()))
    for f in ("late", "missing_punch"):
        summary[f] = db.scalar(select(func.count()).select_from(AttendanceDay).where(*cond, has_flag(f))) or 0
    stmt = select(AttendanceDay).join(Employee, AttendanceDay.employee_id == Employee.id).where(*cond)
    if flag:
        stmt = stmt.where(or_(AttendanceDay.status == flag, has_flag(flag)))
    if search:
        stmt = stmt.where(name_search(search))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Employee.employee_code).offset((page - 1) * page_size).limit(page_size)).unique()
    return {"day": day, "items": [day_out(a) for a in rows], "total": total, "page": page, "page_size": page_size, "summary": summary}


@router.get("/calendar", summary="One employee's month (defaults to yourself)")
def month_calendar(db: DB, user: User = CanView, month: str | None = None, employee_id: int | None = None):
    emp_id = employee_id or user.employee_id
    if emp_id is None:
        raise AppError("Your login isn't linked to an employee record.", code="no_employee")
    emp = check_employee(db, user, emp_id)
    start, end = month_range(month)
    days = db.scalars(select(AttendanceDay).where(AttendanceDay.employee_id == emp.id, AttendanceDay.day >= start,
                                                  AttendanceDay.day <= end).order_by(AttendanceDay.day)).unique().all()
    totals = {}
    for a in days:
        totals[a.status] = totals.get(a.status, 0) + 1
    totals["late"] = sum("late" in a.flags for a in days)
    return {"employee": emp_mini(emp), "start": start, "end": end, "days": [day_out(a) for a in days], "totals": totals,
            "holidays": [{"day": d, "name": n} for d, n in svc.holidays_between(db, start, end).items()]}


class ProcessIn(BaseModel):
    start: date
    end: date


@router.post("/process", summary="Rebuild daily attendance from punches, leave and holidays")
def process(body: ProcessIn, db: DB, _: User = CanUpdate):
    out = svc.process(db, body.start, body.end)
    db.commit()
    return out


class CorrectionIn(BaseModel):
    status: str = Field(pattern="^(present|half_day|absent|leave|holiday|weekly_off)$")
    first_in: time | None = None
    last_out: time | None = None
    note: LongText = Field(min_length=3)


@router.patch("/days/{day_id}", summary="Manual correction (kept when attendance is re-processed)")
def correct(day_id: int, body: CorrectionIn, db: DB, _: User = CanUpdate):
    a = db.get(AttendanceDay, day_id)
    if a is None:
        raise NotFoundError("Attendance day not found")
    before = {"status": a.status, "first_in": a.first_in, "last_out": a.last_out}
    a.status, a.first_in, a.last_out, a.note = body.status, body.first_in, body.last_out, body.note[:300]
    if body.first_in and body.last_out:
        a.worked_minutes = (svc.minutes(body.last_out) - svc.minutes(body.first_in)) % (24 * 60)  # out before in: a night shift
    a.flags = [f for f in (a.flags or []) if f not in ("missing_punch", "absent")]
    if body.status == DayStatus.ABSENT:
        a.flags.append("absent")
    audit.log_event(db, "update", "pay_attendance", a.id, {"employee_id": a.employee_id, "day": a.day, "before": before, "note": a.note,
                                                           "after": {"status": a.status, "first_in": a.first_in, "last_out": a.last_out}})
    db.commit()
    return day_out(a)


@router.get("/anomalies", summary="Unusual attendance patterns (Isolation Forest)")
def anomalies(db: DB, user: User = CanApprove, month: str | None = None):
    start, end = month_range(month)
    end = min(end, date.today())
    return svc.anomalies(db, start, end, scope(db, user))


# ---- Overtime (3.7) ---------------------------------------------------------------------
def ot_out(o: OvertimeEntry) -> dict:
    return {"id": o.id, "employee": emp_mini(o.employee), "day": o.day, "minutes": o.minutes, "hours": round(o.minutes / 60, 2),
            "reason": o.reason, "status": o.status, "decided_at": o.decided_at, "decision_note": o.decision_note}


@router.get("/overtime")
def list_overtime(db: DB, user: User = CanView, status: str | None = Query(None, max_length=12), month: str | None = Query(None, max_length=7)):
    ids = scope(db, user)
    start, end = month_range(month)
    stmt = select(OvertimeEntry).where(OvertimeEntry.day >= start, OvertimeEntry.day <= end)
    if ids is not None:
        stmt = stmt.where(OvertimeEntry.employee_id.in_(ids or {-1}))
    if status:
        stmt = stmt.where(OvertimeEntry.status == status)
    return [ot_out(o) for o in db.scalars(stmt.order_by(OvertimeEntry.day.desc(), OvertimeEntry.id.desc()).limit(500)).unique()]


class OvertimeDecision(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    note: LongText | None = None


@router.post("/overtime/{entry_id}/decide", summary="Manager approves or rejects overtime (a human decision)")
def decide_overtime(entry_id: int, body: OvertimeDecision, db: DB, user: User = CanView):
    o = db.get(OvertimeEntry, entry_id)
    if o is None:
        raise NotFoundError("Overtime entry not found")
    can_decide_for(db, user, o.employee_id)
    if o.status != RequestStatus.PENDING:
        raise AppError(f"This overtime is already {o.status}.", code="bad_status")
    if body.decision == "rejected" and not (body.note or "").strip():
        raise AppError("Add a note explaining the rejection.", code="note_required")
    o.status, o.decided_by_id, o.decided_at, o.decision_note = body.decision, user.id, utcnow(), body.note
    db.commit()
    return ot_out(o)


# ---- Roster (3.4) --------------------------------------------------------------------------
class ShiftIn(BaseModel):
    name: SafeStr = Field(max_length=80)
    code: SafeStr = Field(max_length=20)
    start_time: time
    end_time: time
    grace_minutes: int = Field(10, ge=0, le=120)
    half_day_minutes: int = Field(240, ge=30, le=720)
    weekly_offs: list[int] = Field(default_factory=lambda: [6], max_length=7)
    is_default: bool = False


def shift_out(s: Shift, db) -> dict:
    count = db.scalar(select(func.count()).select_from(ShiftAssignment).where(
        ShiftAssignment.shift_id == s.id, (ShiftAssignment.end_date.is_(None)) | (ShiftAssignment.end_date >= date.today()))) or 0
    return {"id": s.id, "name": s.name, "code": s.code, "start_time": s.start_time, "end_time": s.end_time, "grace_minutes": s.grace_minutes,
            "half_day_minutes": s.half_day_minutes, "weekly_offs": s.weekly_offs, "is_default": s.is_default, "assigned": count}


@router.get("/shifts")
def list_shifts(db: DB, _: User = CanView):
    return [shift_out(s, db) for s in db.scalars(select(Shift).order_by(Shift.start_time))]


def _save_shift(db, s: Shift, body: ShiftIn) -> None:
    if any(d not in range(7) for d in body.weekly_offs):
        raise AppError("Weekly offs are weekday numbers 0 (Mon) to 6 (Sun).", code="bad_weekly_offs")
    if body.start_time == body.end_time:
        raise AppError("Start and end time must differ.", code="bad_times")
    dup = db.scalar(select(Shift.id).where((func.lower(Shift.code) == body.code.lower()) | (func.lower(Shift.name) == body.name.lower()), Shift.id != (s.id or -1)))
    if dup:
        raise ConflictError("A shift with this name or code exists.")
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    if body.is_default:
        for other in db.scalars(select(Shift).where(Shift.id != (s.id or -1))):
            other.is_default = False


@router.post("/shifts", status_code=201)
def create_shift(body: ShiftIn, db: DB, _: User = CanUpdate):
    s = Shift()
    _save_shift(db, s, body)
    db.add(s)
    db.commit()
    return shift_out(s, db)


@router.put("/shifts/{shift_id}")
def update_shift(shift_id: int, body: ShiftIn, db: DB, _: User = CanUpdate):
    s = db.get(Shift, shift_id)
    if s is None:
        raise NotFoundError("Shift not found")
    _save_shift(db, s, body)
    db.commit()
    return shift_out(s, db)


class AssignIn(BaseModel):
    shift_id: int
    employee_ids: list[int] = Field(min_length=1, max_length=500)
    start_date: date
    end_date: date | None = None


@router.post("/shifts/assign", summary="Assign a shift to employees from a date (closes their previous assignment)")
def assign(body: AssignIn, db: DB, _: User = CanUpdate):
    shift = db.get(Shift, body.shift_id)
    if shift is None:
        raise NotFoundError("Shift not found")
    if body.end_date and body.end_date < body.start_date:
        raise AppError("End date is before the start date.", code="bad_dates")
    for emp_id in dict.fromkeys(body.employee_ids):
        if db.get(Employee, emp_id) is None:
            raise NotFoundError(f"Employee {emp_id} not found")
        for a in db.scalars(select(ShiftAssignment).where(ShiftAssignment.employee_id == emp_id, ShiftAssignment.start_date < body.start_date,
                                                          (ShiftAssignment.end_date.is_(None)) | (ShiftAssignment.end_date >= body.start_date))):
            a.end_date = body.start_date - timedelta(days=1)
        for a in db.scalars(select(ShiftAssignment).where(ShiftAssignment.employee_id == emp_id, ShiftAssignment.start_date >= body.start_date)):
            db.delete(a)
        db.add(ShiftAssignment(employee_id=emp_id, shift_id=shift.id, start_date=body.start_date, end_date=body.end_date))
    db.commit()
    return Message(detail=f"{shift.name} assigned to {len(set(body.employee_ids))} employee(s) from {body.start_date.isoformat()}")


def _active_page(db, on: date, ids: set[int] | None, search: str | None, page: int, page_size: int) -> tuple[list[Employee], int]:
    stmt = select(Employee).where(Employee.joining_date <= on, Employee.anonymized.is_(False),
                                  or_(Employee.status != EmployeeStatus.EXITED, Employee.exit_date.is_(None), Employee.exit_date >= on))
    if ids is not None:
        stmt = stmt.where(Employee.id.in_(ids or {-1}))
    if search:
        stmt = stmt.where(or_(name_search(search), Employee.id.in_(select(PayProfile.employee_id).where(PayProfile.biometric_id == search.strip()))))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    return db.scalars(stmt.order_by(Employee.employee_code).offset((page - 1) * page_size).limit(page_size)).unique().all(), total


@router.get("/roster", summary="Shift of every active employee on a date")
def roster(db: DB, user: User = CanView, on: date | None = None, search: str | None = Query(None, max_length=80),
           page: int = Query(1, ge=1, le=100_000), page_size: int = Query(50, ge=1, le=200)):
    on = on or date.today()
    emps, total = _active_page(db, on, scope(db, user), search, page, page_size)
    resolver = svc.ShiftResolver(db, {e.id for e in emps})
    items = [{"employee": emp_mini(e), "shift": {"id": (s := resolver(e.id, on)).id, "name": s.name, "code": s.code}} for e in emps]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


# ---- Biometric (3.2) -------------------------------------------------------------------------
@router.post("/import/preview", summary="Read a punch export and suggest a column mapping", max_body_size=UPLOAD_BODY)
def import_preview(db: DB, _: User = CanUpdate, file: UploadFile = File(...)):
    data = documents.read_upload(file, allowed=svc.IMPORT_EXTENSIONS)
    headers, rows = svc.read_table(file.filename or "punches.csv", data)
    return {"headers": headers, "sample": rows[:8], "rows": len(rows), "suggested": svc.suggest_mapping(headers)}


class MappingIn(BaseModel):
    id_column: str | None = Field(None, max_length=200)
    id_type: str = Field("employee_code", pattern="^(employee_code|biometric_id)$")
    datetime_column: str | None = Field(None, max_length=200)
    date_column: str | None = Field(None, max_length=200)
    time_column: str | None = Field(None, max_length=200)


@router.post("/import", summary="Import punches with the confirmed column mapping, then process attendance", max_body_size=UPLOAD_BODY)
def import_punches(db: DB, _: User = CanUpdate, file: UploadFile = File(...), mapping: str = Form(..., max_length=2000)):
    try:
        m = MappingIn(**json.loads(mapping)).model_dump()
    except (ValueError, TypeError) as exc:
        raise AppError("Invalid mapping", code="bad_mapping") from exc
    data = documents.read_upload(file, allowed=svc.IMPORT_EXTENSIONS)
    headers, rows = svc.read_table(file.filename or "punches.csv", data)
    out = svc.import_punches(db, headers, rows, m)
    db.commit()
    return out


@router.get("/device", summary="Whether a ZKTeco device is configured")
def device_status(_: User = CanUpdate):
    from app.core.config import settings

    return {"configured": svc.device_configured(), "ip": settings.zk_device_ip or None}


@router.post("/device/pull", summary="Pull logs from the ZKTeco device (pyzk)")
def device_pull(db: DB, _: User = CanUpdate):
    out = svc.pull_from_device(db)
    db.commit()
    return out


class ProfileIn(BaseModel):
    uan: str | None = Field(None, pattern=r"^\d{12}$")
    esic_number: str | None = Field(None, pattern=r"^\d{10,17}$")
    pt_state: SafeStr | None = Field(None, max_length=40)
    pf_applicable: bool = True
    biometric_id: SafeStr | None = Field(None, max_length=30)


def profile_out(e: Employee, p: PayProfile | None, *, reveal: bool = False) -> dict:
    show = (lambda v: v) if reveal else mask_tail
    return {"employee": emp_mini(e), "uan": show(p.uan) if p else None, "esic_number": show(p.esic_number) if p else None, "masked": not reveal,
            "pt_state": p.pt_state if p else None, "pf_applicable": p.pf_applicable if p else True, "biometric_id": p.biometric_id if p else None,
            "site_state": e.site.state if e.site else None}


@router.get("/profiles", summary="Device IDs and statutory numbers per employee (numbers masked)")
def profiles(db: DB, _: User = CanUpdate, search: str | None = Query(None, max_length=80),
             page: int = Query(1, ge=1, le=100_000), page_size: int = Query(50, ge=1, le=100)):
    emps, total = _active_page(db, date.today(), None, search, page, page_size)
    profs = {p.employee_id: p for p in db.scalars(select(PayProfile).where(PayProfile.employee_id.in_([e.id for e in emps] or [-1]))).unique()}
    return {"items": [profile_out(e, profs.get(e.id)) for e in emps], "total": total, "page": page, "page_size": page_size}


@router.get("/profiles/{employee_id}", summary="One employee's numbers, unmasked (needs view_sensitive; audited)")
def get_profile(employee_id: int, db: DB, user: User = CanUpdate):
    if not can(db, user, Action.VIEW_SENSITIVE):
        raise PermissionDeniedError("You don't have permission to view sensitive data.")
    emp = db.get(Employee, employee_id)
    if emp is None:
        raise NotFoundError("Employee not found")
    p = db.scalar(select(PayProfile).where(PayProfile.employee_id == employee_id))
    audit.log_event(db, "view_sensitive", "pay_profiles", p.id if p else None, {"employee_id": employee_id})
    db.commit()
    return profile_out(emp, p, reveal=True)


@router.put("/profiles/{employee_id}")
def save_profile(employee_id: int, body: ProfileIn, db: DB, user: User = CanUpdate):
    if not can(db, user, Action.VIEW_SENSITIVE):
        raise PermissionDeniedError("You don't have permission to edit sensitive data.")
    emp = db.get(Employee, employee_id)
    if emp is None:
        raise NotFoundError("Employee not found")
    if body.biometric_id and db.scalar(select(PayProfile.id).where(PayProfile.biometric_id == body.biometric_id, PayProfile.employee_id != employee_id)):
        raise ConflictError("This device ID is mapped to another employee.")
    p = db.scalar(select(PayProfile).where(PayProfile.employee_id == employee_id))
    if p is None:
        p = PayProfile(employee_id=employee_id)
        db.add(p)
    for k, v in body.model_dump().items():
        setattr(p, k, v or None if k != "pf_applicable" else v)
    db.commit()
    return profile_out(emp, p)

