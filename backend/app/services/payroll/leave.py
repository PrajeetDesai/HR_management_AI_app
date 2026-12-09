"""
Leave management (3.3): types, accrual, balances, holidays, applications through the
existing `leave_request` approval workflow, and balance updates on approval.

Balance for a year = opening (carried forward) + accrued + adjusted - used - pending.
Accrual: "yearly" = full quota from 1 January; "monthly" = quota/12 for every month
started so far. Unpaid (LOP) types have no balance and reduce pay instead.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ConflictError
from app.models.employee import Employee
from app.models.payroll import AttendanceDay, DayStatus, LeaveBalance, LeaveRequest, LeaveType, RequestStatus
from app.models.user import User
from app.services import approval_engine as approvals
from app.services.payroll.attendance import ShiftResolver, daterange, holidays_between, is_working_day


def working_days(db: Session, employee_id: int, start: date, end: date, *, half_day: bool = False) -> float:
    if half_day:
        if start != end:
            raise AppError("A half day must start and end on the same date.", code="bad_half_day")
    resolver = ShiftResolver(db, {employee_id})
    holidays = holidays_between(db, start, end)
    days = sum(1 for d in daterange(start, end) if is_working_day(resolver(employee_id, d), d, holidays))
    return days * 0.5 if half_day else float(days)


def accrued(lt: LeaveType, year: int, as_of: date) -> float:
    if not lt.paid:
        return 0.0
    if lt.accrual == "monthly":
        months = 0 if year > as_of.year else 12 if year < as_of.year else as_of.month
        return round(lt.annual_quota / 12 * months, 2)
    return 0.0 if year > as_of.year else float(lt.annual_quota)


def balance_row(db: Session, employee_id: int, lt: LeaveType, year: int) -> LeaveBalance:
    row = db.scalar(select(LeaveBalance).where(LeaveBalance.employee_id == employee_id, LeaveBalance.leave_type_id == lt.id,
                                               LeaveBalance.year == year))
    if row is None:
        row = LeaveBalance(employee_id=employee_id, leave_type_id=lt.id, year=year, opening=0, adjusted=0, used=0)
        db.add(row)
        db.flush()
    return row


def pending_days(db: Session, employee_id: int, lt_id: int, year: int, exclude_id: int | None = None) -> float:
    stmt = select(LeaveRequest).where(LeaveRequest.employee_id == employee_id, LeaveRequest.leave_type_id == lt_id,
                                      LeaveRequest.status == RequestStatus.PENDING)
    return sum(r.days for r in db.scalars(stmt).unique() if r.start_date.year == year and r.id != exclude_id)


def balance(db: Session, employee_id: int, lt: LeaveType, year: int, as_of: date | None = None) -> dict:
    as_of = as_of or date.today()
    if year > as_of.year:  # looking ahead (e.g. in December): next year's balance as on 1 January
        as_of = date(year, 1, 1)
    row = balance_row(db, employee_id, lt, year)
    acc = accrued(lt, year, as_of)
    pend = pending_days(db, employee_id, lt.id, year)
    available = round(row.opening + acc + row.adjusted - row.used - pend, 2)
    return {"leave_type": lt, "year": year, "opening": row.opening, "accrued": acc, "adjusted": row.adjusted, "used": row.used,
            "pending": pend, "available": available if lt.paid else None, "annual_quota": lt.annual_quota}


def check_dates(start: date, end: date) -> None:
    if end < start:
        raise AppError("The end date is before the start date.", code="bad_dates")
    if start.year != end.year:
        raise AppError("Apply separately for each calendar year.", code="bad_dates")
    if not date.today().year - 1 <= start.year <= date.today().year + 2:
        raise AppError("Choose dates from last year up to two years ahead.", code="bad_dates")


def apply(db: Session, user: User, data: dict) -> LeaveRequest:
    if user.employee_id is None:
        raise AppError("Your login isn't linked to an employee record.", code="no_employee")
    emp = db.get(Employee, user.employee_id)
    lt = db.get(LeaveType, data["leave_type_id"])
    if lt is None or not lt.is_active:
        raise AppError("Choose a valid leave type.", code="bad_type")
    start, end, half = data["start_date"], data["end_date"], data.get("half_day", False)
    check_dates(start, end)
    if half and not lt.allow_half_day:
        raise AppError(f"{lt.name} can't be taken as a half day.", code="bad_half_day")
    if start < emp.joining_date:
        raise AppError("The leave starts before your joining date.", code="bad_dates")
    overlap = db.scalar(select(LeaveRequest.id).where(
        LeaveRequest.employee_id == emp.id, LeaveRequest.status.in_([RequestStatus.PENDING, RequestStatus.APPROVED]),
        LeaveRequest.start_date <= end, LeaveRequest.end_date >= start))
    if overlap:
        raise ConflictError("You already have leave on some of these dates.")
    days = working_days(db, emp.id, start, end, half_day=half)
    if days <= 0:
        raise AppError("These dates are all weekly offs or holidays.", code="no_working_days")
    if lt.paid:
        available = balance(db, emp.id, lt, start.year, as_of=max(date.today(), start))["available"]
        if days > available:
            raise AppError(f"Not enough {lt.name} balance: {days:g} day(s) requested, {available:g} available. "
                           "Choose Leave without pay for the rest.", code="insufficient_balance")
    req = LeaveRequest(employee_id=emp.id, leave_type_id=lt.id, start_date=start, end_date=end, half_day=half, days=days,
                       reason=data.get("reason") or "", status=RequestStatus.PENDING, requested_by_id=user.id)
    db.add(req)
    db.flush()
    period = start.strftime("%d %b") + ("" if start == end else f" - {end.strftime('%d %b %Y')}")
    ar = approvals.submit(db, "leave_request", requester=user, entity_type="leave", entity_id=req.id,
                          title=f"{lt.name}: {emp.full_name}, {period} ({days:g} day{'s' if days != 1 else ''})",
                          payload={"employee": emp.full_name, "leave_type": lt.name, "from": start.isoformat(), "to": end.isoformat(),
                                   "days": days, "reason": req.reason or "-"})
    req.approval_request_id = ar.id
    if ar.status == "approved":  # no approver in the chain (e.g. CEO) - approved at once
        mark_approved(db, req)
    db.flush()
    return req


def mark_approved(db: Session, req: LeaveRequest) -> None:
    req.status = RequestStatus.APPROVED
    if req.leave_type.paid:
        balance_row(db, req.employee_id, req.leave_type, req.start_date.year).used += req.days
    resolver = ShiftResolver(db, {req.employee_id})
    holidays = holidays_between(db, req.start_date, req.end_date)
    for d in daterange(req.start_date, req.end_date):
        if not is_working_day(resolver(req.employee_id, d), d, holidays):
            continue
        row = db.scalar(select(AttendanceDay).where(AttendanceDay.employee_id == req.employee_id, AttendanceDay.day == d))
        if row is None:
            db.add(AttendanceDay(employee_id=req.employee_id, day=d, status=DayStatus.LEAVE, flags=[]))
        elif not row.first_in and not req.half_day:
            row.status, row.flags = DayStatus.LEAVE, []
    db.flush()


def cancel(db: Session, req: LeaveRequest, actor: User) -> None:
    if req.status == RequestStatus.PENDING:
        if req.approval_request_id:
            approvals.cancel(db, req.approval_request_id, actor)  # the hook sets status
        req.status = RequestStatus.CANCELLED
    elif req.status == RequestStatus.APPROVED:
        if req.start_date <= date.today():
            raise AppError("Leave that has started can't be cancelled. Ask HR to adjust it.", code="started")
        if req.leave_type.paid:
            balance_row(db, req.employee_id, req.leave_type, req.start_date.year).used -= req.days
        for row in db.scalars(select(AttendanceDay).where(AttendanceDay.employee_id == req.employee_id,
                                                          AttendanceDay.day >= req.start_date, AttendanceDay.day <= req.end_date)):
            if row.status == DayStatus.LEAVE:
                db.delete(row)
        req.status = RequestStatus.CANCELLED
    else:
        raise AppError(f"This leave is already {req.status}.", code="bad_status")
    db.flush()


@approvals.on_decision("leave_request", "leave")
def _leave_decided(db: Session, request) -> None:
    req = db.get(LeaveRequest, int(request.entity_id))
    if req is None or req.approval_request_id != request.id or req.status != RequestStatus.PENDING:
        return
    if request.status == "approved":
        mark_approved(db, req)
    elif request.status == "rejected":
        req.status = RequestStatus.REJECTED
    else:
        req.status = RequestStatus.CANCELLED
    db.flush()
