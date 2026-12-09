"""
Row-level data access (DPDP "role-based data access").

Module permissions decide *whether* a user can use a feature; this module
decides *which employee records* they can see:

    Admin / HR -> all employees
    Manager    -> self + everyone in their reporting line (recursive)
    Employee   -> self only
"""
from __future__ import annotations

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.core.permissions import Role
from app.models.employee import Employee
from app.models.user import User


def reporting_line_ids(db: Session, manager_employee_id: int) -> set[int]:
    """All direct and indirect reports of an employee (recursive CTE, portable)."""
    tree = select(Employee.id).where(Employee.manager_id == manager_employee_id).cte("tree", recursive=True)
    tree = tree.union(select(Employee.id).where(Employee.manager_id == tree.c.id))
    return set(db.scalars(select(tree.c.id)))


def visible_employee_ids(db: Session, user: User) -> set[int] | None:
    """None means 'no restriction'. An empty set means 'nothing visible'."""
    if user.role in (Role.ADMIN, Role.HR):
        return None
    if user.employee_id is None:
        return set()
    if user.role == Role.MANAGER:
        return {user.employee_id} | reporting_line_ids(db, user.employee_id)
    return {user.employee_id}


def scope_employee_query(db: Session, user: User, stmt: Select) -> Select:
    ids = visible_employee_ids(db, user)
    if ids is None:
        return stmt
    return stmt.where(Employee.id.in_(ids or {-1}))


def can_view_employee(db: Session, user: User, employee_id: int) -> bool:
    ids = visible_employee_ids(db, user)
    return ids is None or employee_id in ids
