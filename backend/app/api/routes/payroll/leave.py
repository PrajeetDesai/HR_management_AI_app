"""Leave (3.3): types, holidays, balances, applications (leave_request workflow) and the team calendar."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DB
from app.api.routes.payroll.common import CanCreate, CanUpdate, CanView, check_employee, emp_mini, month_range, scope
from app.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.models.employee import Employee
from app.models.payroll import Holiday, LeaveRequest, LeaveType, RequestStatus
from app.models.user import User
from app.schemas.common import LongText, Message, SafeStr
from app.services.payroll import leave as svc

router = APIRouter(prefix="/leave", tags=["Leave"])
Year = Query(None, ge=2000, le=2100)


def type_out(t: LeaveType) -> dict:
    return {"id": t.id, "code": t.code, "name": t.name, "annual_quota": t.annual_quota, "accrual": t.accrual,
            "carry_forward_max": t.carry_forward_max, "paid": t.paid, "allow_half_day": t.allow_half_day, "is_active": t.is_active}


def req_out(r: LeaveRequest) -> dict:
    return {"id": r.id, "employee": emp_mini(r.employee), "leave_type": {"id": r.leave_type.id, "code": r.leave_type.code, "name": r.leave_type.name,
            "paid": r.leave_type.paid}, "start_date": r.start_date, "end_date": r.end_date, "half_day": r.half_day, "days": r.days,
            "reason": r.reason, "status": r.status, "approval_request_id": r.approval_request_id, "created_at": r.created_at}


# ---- Types & holidays --------------------------------------------------------------
class LeaveTypeIn(BaseModel):
    code: SafeStr = Field(max_length=10)
    name: SafeStr = Field(max_length=80)
    annual_quota: float = Field(0, ge=0, le=365)
    accrual: str = Field("yearly", pattern="^(yearly|monthly)$")
    carry_forward_max: float = Field(0, ge=0, le=365)
    paid: bool = True
    allow_half_day: bool = True
    is_active: bool = True


@router.get("/types")
def types(db: DB, _: User = CanView):
    return [type_out(t) for t in db.scalars(select(LeaveType).order_by(LeaveType.paid.desc(), LeaveType.code))]


@router.post("/types", status_code=201)
def create_type(body: LeaveTypeIn, db: DB, _: User = CanUpdate):
    if db.scalar(select(LeaveType.id).where(LeaveType.code == body.code.upper())):
        raise ConflictError("A leave type with this code exists.")
    t = LeaveType(**{**body.model_dump(), "code": body.code.upper()})
    db.add(t)
    db.commit()
    return type_out(t)


@router.put("/types/{type_id}")
def update_type(type_id: int, body: LeaveTypeIn, db: DB, _: User = CanUpdate):
    t = db.get(LeaveType, type_id)
    if t is None:
        raise NotFoundError("Leave type not found")
    if db.scalar(select(LeaveType.id).where(LeaveType.code == body.code.upper(), LeaveType.id != t.id)):
        raise ConflictError("A leave type with this code exists.")
    for k, v in body.model_dump().items():
        setattr(t, k, v.upper() if k == "code" else v)
    db.commit()
    return type_out(t)


class HolidayIn(BaseModel):
    day: date
    name: SafeStr = Field(max_length=120)


@router.get("/holidays")
def holidays(db: DB, _: User = CanView, year: int | None = Year):
    y = year or date.today().year
    return [{"id": h.id, "day": h.day, "name": h.name} for h in db.scalars(
        select(Holiday).where(Holiday.day >= date(y, 1, 1), Holiday.day <= date(y, 12, 31)).order_by(Holiday.day))]


@router.post("/holidays", status_code=201)
def add_holiday(body: HolidayIn, db: DB, _: User = CanUpdate):
    if db.scalar(select(Holiday.id).where(Holiday.day == body.day)):
        raise ConflictError("There is already a holiday on this date.")
    h = Holiday(day=body.day, name=body.name)
    db.add(h)
    db.commit()
    return {"id": h.id, "day": h.day, "name": h.name}


@router.delete("/holidays/{holiday_id}", response_model=Message)
def delete_holiday(holiday_id: int, db: DB, _: User = CanUpdate):
    h = db.get(Holiday, holiday_id)
    if h is None:
        raise NotFoundError("Holiday not found")
    db.delete(h)
    db.commit()
    return Message(detail="Holiday removed")


# ---- Balances ------------------------------------------------------------------------
def _balances(db, emp_id: int, year: int) -> list[dict]:
    out = []
    for t in db.scalars(select(LeaveType).where(LeaveType.is_active.is_(True)).order_by(LeaveType.paid.desc(), LeaveType.code)):
        b = svc.balance(db, emp_id, t, year)
        out.append({**b, "leave_type": type_out(t)})
    return out


@router.get("/balances", summary="Leave balances (yourself by default)")
def balances(db: DB, user: User = CanView, employee_id: int | None = None, year: int | None = Year):
    emp_id = employee_id or user.employee_id
    if emp_id is None:
        raise AppError("Your login isn't linked to an employee record.", code="no_employee")
    emp = check_employee(db, user, emp_id)
    out = {"employee": emp_mini(emp), "year": year or date.today().year, "balances": _balances(db, emp.id, year or date.today().year)}
    db.commit()  # balance rows are created on first use
    return out


class AdjustIn(BaseModel):
    employee_id: int
    leave_type_id: int
    year: int = Field(ge=2000, le=2100)
    opening: float | None = Field(None, ge=0, le=365)
    adjusted: float | None = Field(None, ge=-365, le=365)


@router.post("/balances/adjust", summary="HR: set the carried-forward opening balance or an adjustment")
def adjust(body: AdjustIn, db: DB, _: User = CanUpdate):
    t = db.get(LeaveType, body.leave_type_id)
    if t is None or db.get(Employee, body.employee_id) is None:
        raise NotFoundError("Employee or leave type not found")
    row = svc.balance_row(db, body.employee_id, t, body.year)
    if body.opening is not None:
        if body.opening > t.carry_forward_max and t.carry_forward_max >= 0 and body.opening:
            raise AppError(f"{t.name} allows carrying forward at most {t.carry_forward_max:g} days.", code="over_carry_forward")
        row.opening = body.opening
    if body.adjusted is not None:
        row.adjusted = body.adjusted
    db.commit()
    return svc.balance(db, body.employee_id, t, body.year)


# ---- Requests -------------------------------------------------------------------------
class ApplyIn(BaseModel):
    leave_type_id: int
    start_date: date
    end_date: date
    half_day: bool = False
    reason: LongText = ""


@router.post("/requests/preview", summary="Working days and balance for a planned leave (nothing is saved)")
def preview(body: ApplyIn, db: DB, user: User = CanCreate):
    if user.employee_id is None:
        raise AppError("Your login isn't linked to an employee record.", code="no_employee")
    t = db.get(LeaveType, body.leave_type_id)
    if t is None:
        raise NotFoundError("Leave type not found")
    svc.check_dates(body.start_date, body.end_date)
    days = svc.working_days(db, user.employee_id, body.start_date, body.end_date, half_day=body.half_day)
    b = svc.balance(db, user.employee_id, t, body.start_date.year, as_of=max(date.today(), body.start_date))
    db.commit()
    return {"days": days, "available": b["available"], "paid": t.paid}


@router.post("/requests", status_code=201, summary="Apply for leave (sent to your manager for approval)")
def apply(body: ApplyIn, db: DB, user: User = CanCreate):
    req = svc.apply(db, user, body.model_dump())
    db.commit()
    db.refresh(req)
    return req_out(req)


@router.get("/requests")
def list_requests(db: DB, user: User = CanView, mine: bool = True, status: str | None = Query(None, max_length=15), year: int | None = Year):
    stmt = select(LeaveRequest)
    if mine:
        stmt = stmt.where(LeaveRequest.employee_id == (user.employee_id or -1))
    else:
        ids = scope(db, user)
        if ids is not None:
            stmt = stmt.where(LeaveRequest.employee_id.in_(ids or {-1}))
    if status:
        stmt = stmt.where(LeaveRequest.status == status)
    if year:
        stmt = stmt.where(LeaveRequest.start_date >= date(year, 1, 1), LeaveRequest.start_date <= date(year, 12, 31))
    return [req_out(r) for r in db.scalars(stmt.order_by(LeaveRequest.start_date.desc()).limit(300)).unique()]


@router.post("/requests/{request_id}/cancel")
def cancel(request_id: int, db: DB, user: User = CanView):
    r = db.get(LeaveRequest, request_id)
    if r is None:
        raise NotFoundError("Leave request not found")
    is_hr = user.role in ("admin", "hr")
    if r.employee_id != user.employee_id and not is_hr:
        raise PermissionDeniedError("You can only cancel your own leave.")
    svc.cancel(db, r, user)
    db.commit()
    return req_out(r)


@router.get("/calendar", summary="Team leave calendar for a month (approved and pending)")
def team_calendar(db: DB, user: User = CanView, month: str | None = None, search: str | None = Query(None, max_length=80)):
    start, end = month_range(month)
    ids = scope(db, user)
    stmt = select(LeaveRequest).where(LeaveRequest.status.in_([RequestStatus.APPROVED, RequestStatus.PENDING]),
                                      LeaveRequest.start_date <= end, LeaveRequest.end_date >= start)
    if ids is not None:
        stmt = stmt.where(LeaveRequest.employee_id.in_(ids or {-1}))
    items = [req_out(r) for r in db.scalars(stmt.order_by(LeaveRequest.start_date)).unique()]
    if search:
        items = [i for i in items if search.lower() in i["employee"]["full_name"].lower()]
    return {"start": start, "end": end, "items": items,
            "holidays": [{"day": h.day, "name": h.name} for h in db.scalars(select(Holiday).where(Holiday.day >= start, Holiday.day <= end))]}
