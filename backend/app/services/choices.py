"""The first matches for a list someone picks a person from. `total` tells the page whether to offer a search."""
from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.employee import Department, Employee, EmployeeStatus
from app.models.user import User
from app.services.paging import count
from app.services.search import contains, words

LIMIT = 100


def employees(db: Session, search: str | None = None, *where, limit: int = LIMIT) -> dict:
    """People who work here now, by name or code: {"items": [{id, employee_code, full_name, department}], "total"}."""
    stmt = (select(Employee.id, Employee.employee_code, Employee.first_name, Employee.last_name, Department.name)
            .outerjoin(Department, Employee.department_id == Department.id)
            .where(Employee.status != EmployeeStatus.EXITED, Employee.anonymized.is_(False), *where))
    if search:
        stmt = stmt.where(words(search, Employee.first_name, Employee.last_name, Employee.employee_code))
    rows = db.execute(stmt.order_by(Employee.first_name, Employee.last_name, Employee.id).limit(limit)).all()
    return {"items": [{"id": i, "employee_code": code, "full_name": f"{first} {last}".strip(), "department": department} for i, code, first, last, department in rows],
            "total": count(db, stmt.with_only_columns(Employee.id)) if len(rows) == limit else len(rows)}


def users(db: Session, roles: Iterable[str], search: str | None = None, limit: int = LIMIT) -> dict:
    """Active users with one of the roles, by name or e-mail: {"items": [{id, full_name, role}], "total"}."""
    stmt = select(User.id, User.full_name, User.role).where(User.is_active.is_(True), User.role.in_(list(roles)))
    if search:
        stmt = stmt.where(contains(search, User.full_name, User.email))
    rows = db.execute(stmt.order_by(User.full_name, User.id).limit(limit)).all()
    return {"items": [{"id": i, "full_name": name, "role": role} for i, name, role in rows],
            "total": count(db, stmt.with_only_columns(User.id)) if len(rows) == limit else len(rows)}
