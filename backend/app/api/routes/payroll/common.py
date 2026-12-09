"""Shared helpers for the attendance & payroll and compliance APIs: permission guards, scoping, serialisers."""
from __future__ import annotations

from datetime import date

from fastapi import Depends
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module
from app.models.employee import Employee
from app.models.user import User
from app.services.access_scope import visible_employee_ids
from app.services.permissions import has_permission
from app.services.search import words

AP, CE = Module.ATTENDANCE_PAYROLL, Module.COMPLIANCE_EXIT
CanView = Depends(require_permission(AP, Action.VIEW))
CanCreate = Depends(require_permission(AP, Action.CREATE))
CanApprove = Depends(require_permission(AP, Action.APPROVE))
CanUpdate = Depends(require_permission(AP, Action.UPDATE))  # HR: attendance processing, roster, payroll runs
CanDelete = Depends(require_permission(AP, Action.DELETE))
CanExportCompliance = Depends(require_permission(CE, Action.EXPORT))  # compliance files, statutory settings (read)
CanUpdateCompliance = Depends(require_permission(CE, Action.UPDATE))  # statutory settings (write), challans


def can(db: Session, user: User, action: Action, module: Module = AP) -> bool:
    return has_permission(db, user.role, module, action)


def scope(db: Session, user: User) -> set[int] | None:
    """Employee ids the user may see: None = everyone (HR/Admin), else self (+ reporting line for managers)."""
    return visible_employee_ids(db, user)


def check_employee(db: Session, user: User, employee_id: int) -> Employee:
    ids = scope(db, user)
    emp = db.get(Employee, employee_id)
    if emp is None or (ids is not None and employee_id not in ids):
        raise NotFoundError("Employee not found")
    return emp


def can_decide_for(db: Session, user: User, employee_id: int) -> None:
    """Approve/reject for someone else in your scope (never yourself)."""
    if not can(db, user, Action.APPROVE) and not can(db, user, Action.UPDATE):
        raise PermissionDeniedError("You can't approve this.")
    if user.employee_id == employee_id and user.role != "admin":
        raise PermissionDeniedError("You can't approve your own entry.")
    check_employee(db, user, employee_id)


def month_range(month: str | None) -> tuple[date, date]:
    from app.services.payroll.payroll import month_bounds

    if month:
        try:
            y, m = (int(x) for x in month.split("-"))
            return month_bounds(y, m)
        except (ValueError, TypeError) as exc:
            raise AppError("Month must look like 2026-11", code="bad_month") from exc
    today = date.today()
    return month_bounds(today.year, today.month)


def name_search(text: str):
    """Match an employee's name or code (needs Employee in the query)."""
    return words(text, Employee.first_name, Employee.last_name, Employee.employee_code)


def emp_mini(e: Employee | None) -> dict | None:
    return None if e is None else {"id": e.id, "employee_code": e.employee_code, "full_name": e.full_name,
                                   "department": e.department.name if e.department else None}
