"""
Employee master service - the one place that creates employee records.

Used by the Employees API and by Onboarding's "Employee record" step, so both
apply the same checks. Sensitive fields (Aadhaar, PAN, bank, salary) are
encrypted by the column types; every change is audit-logged automatically.
"""
from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ConflictError
from app.models.employee import Department, Designation, Employee, Project, Site
from app.services.access_scope import reporting_line_ids


def validate_refs(db: Session, data: dict, employee_id: int | None = None) -> None:
    for field, model in (("department_id", Department), ("designation_id", Designation),
                         ("site_id", Site), ("project_id", Project), ("manager_id", Employee)):
        value = data.get(field)
        if value is not None and db.get(model, value) is None:
            raise AppError(f"{field.replace('_id', '').capitalize()} not found", code="invalid_reference")
    mgr = data.get("manager_id")
    if employee_id and mgr:
        if mgr == employee_id or mgr in reporting_line_ids(db, employee_id):
            raise AppError("An employee cannot report to themselves or to someone in their own reporting line.")


def create_employee(db: Session, data: dict) -> Employee:
    """`data` is validated EmployeeCreate data. Flushes (caller commits)."""
    data = dict(data)
    validate_refs(db, data)
    data["email"] = data["email"].lower()
    if db.scalar(select(Employee.id).where(or_(Employee.employee_code == data["employee_code"], Employee.email == data["email"]))):
        raise ConflictError("An employee with this code or email already exists.")
    data["last_name"] = data.get("last_name") or ""
    emp = Employee(**data)
    db.add(emp)
    db.flush()
    return emp
