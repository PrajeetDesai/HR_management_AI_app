"""DPDP Act 2023: consent, data access (export) and erasure requests."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from sqlalchemy import func, select

from app.api.deps import DB, client_ip, require_permission
from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module
from app.db.base import utcnow
from app.models.employee import Employee, EmployeeStatus
from app.models.misc import DataRequestStatus, DataRequestType, DataSubjectRequest
from app.models.user import User
from app.schemas.common import Page
from app.schemas.misc import ConsentUpdate, DataRequestCreate, DataRequestOut, DataRequestResolve
from app.services import audit, notifications, privacy
from app.services.access_scope import can_view_employee
from app.services.permissions import has_permission

router = APIRouter(prefix="/privacy", tags=["Privacy (DPDP)"])
CanView = Depends(require_permission(Module.PRIVACY, Action.VIEW))


def _employee(db, user: User, employee_id: int) -> Employee:
    emp = db.get(Employee, employee_id)
    if emp is None or not can_view_employee(db, user, employee_id):
        raise NotFoundError("Employee not found")
    return emp


def _is_privacy_admin(db, user: User) -> bool:
    return has_permission(db, user.role, Module.PRIVACY, Action.APPROVE)


@router.get("/consents/{employee_id}")
def get_consents(employee_id: int, db: DB, user: User = CanView):
    _employee(db, user, employee_id)
    if user.employee_id != employee_id and not _is_privacy_admin(db, user):
        raise PermissionDeniedError("You can only see your own consent.")
    return list(privacy.current_consents(db, employee_id).values())


@router.post("/consents/{employee_id}")
def update_consent(employee_id: int, body: ConsentUpdate, request: Request, db: DB,
                   user: User = Depends(require_permission(Module.PRIVACY, Action.CREATE))):
    _employee(db, user, employee_id)
    # Consent is the data principal's own choice; HR/Admin may record it on their behalf.
    if user.employee_id != employee_id and not _is_privacy_admin(db, user):
        raise PermissionDeniedError("You can only change your own consent.")
    try:
        privacy.record_consent(db, employee_id, body.purpose, body.granted, by_user_id=user.id,
                               ip=client_ip(request), notice_version=body.notice_version)
    except ValueError as exc:
        raise AppError(str(exc)) from exc
    db.commit()
    return list(privacy.current_consents(db, employee_id).values())


@router.get("/requests", response_model=Page[DataRequestOut])
def list_requests(db: DB, user: User = CanView, status: str | None = Query(None, max_length=12),
                  page: int = Query(1, ge=1, le=1_000_000), page_size: int = Query(20, ge=1, le=100)):
    stmt = select(DataSubjectRequest)
    if not _is_privacy_admin(db, user):
        stmt = stmt.where(DataSubjectRequest.requested_by_id == user.id)
    if status:
        stmt = stmt.where(DataSubjectRequest.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(DataSubjectRequest.created_at.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return Page(items=rows, total=total, page=page, page_size=page_size)


@router.post("/requests", response_model=DataRequestOut, status_code=201)
def create_request(body: DataRequestCreate, db: DB,
                   user: User = Depends(require_permission(Module.PRIVACY, Action.CREATE))):
    employee_id = body.employee_id or user.employee_id
    if employee_id is None:
        raise AppError("Your login is not linked to an employee record.")
    if employee_id != user.employee_id and not _is_privacy_admin(db, user):
        raise PermissionDeniedError("You can only raise requests about your own data.")
    _employee(db, user, employee_id)
    req = DataSubjectRequest(employee_id=employee_id, request_type=body.request_type, reason=body.reason,
                             requested_by_id=user.id)
    db.add(req)
    db.flush()
    notifications.notify_role(db, "hr", "New data privacy request",
                              f"A {body.request_type} request was raised (#{req.id}).", link="/privacy",
                              category="approval")
    db.commit()
    return req


@router.post("/requests/{request_id}/resolve", response_model=DataRequestOut)
def resolve_request(request_id: int, body: DataRequestResolve, db: DB,
                    user: User = Depends(require_permission(Module.PRIVACY, Action.APPROVE))):
    req = db.get(DataSubjectRequest, request_id)
    if req is None:
        raise NotFoundError("Request not found")
    if req.status != DataRequestStatus.PENDING:
        raise AppError("This request has already been handled.")
    if body.action == "complete" and req.request_type == DataRequestType.ERASURE:
        emp = db.get(Employee, req.employee_id)
        if emp:
            if user.employee_id == emp.id:
                raise PermissionDeniedError("Another HR colleague or an Admin handles your own request.")
            if emp.status != EmployeeStatus.EXITED and privacy.has_payroll_records(db, emp.id):
                raise AppError("This person is still employed and on the payroll. Complete the exit first, then erase the data.", code="still_employed")
            privacy.erase_employee(db, emp)
            audit.log_event(db, "erase", "employees", emp.id, {"request": req.id})
    req.status = DataRequestStatus.COMPLETED if body.action == "complete" else DataRequestStatus.REJECTED
    req.resolution_note = body.note
    req.handled_by_id = user.id
    req.completed_at = utcnow()
    if req.requested_by_id:
        notifications.notify(db, [req.requested_by_id], f"Your data {req.request_type} request was {req.status}",
                             body.note or "", category="info")
    db.commit()
    return req


def _export_response(db, emp: Employee, user: User) -> Response:
    data = privacy.export_employee_data(db, emp, own=user.employee_id == emp.id)
    audit.log_event(db, "export", "employees", emp.id, {"type": "dpdp_data_export"})
    db.commit()
    return Response(
        json.dumps(data, indent=2, default=str),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="employee-{emp.employee_code}-data.json"',
                 "Cache-Control": "no-store"},
    )


@router.get("/employees/{employee_id}/export", summary="Download all data held about an employee (JSON)")
def export_employee(employee_id: int, db: DB, user: User = Depends(require_permission(Module.PRIVACY, Action.EXPORT))):
    return _export_response(db, _employee(db, user, employee_id), user)


@router.get("/me/export", summary="Download my own data (right to access)")
def export_me(db: DB, user: User = CanView):
    if user.employee_id is None:
        raise AppError("Your login is not linked to an employee record.")
    return _export_response(db, _employee(db, user, user.employee_id), user)
