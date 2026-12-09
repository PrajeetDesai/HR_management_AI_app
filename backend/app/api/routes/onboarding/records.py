"""Employee record (2.4) with an auto-generated employee code (2.3); the code format lives in Settings."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.deps import DB, CurrentUser, require_permission
from app.api.routes.onboarding.common import CanCreate, CanView, can, get_joiner
from app.core.errors import AppError, PermissionDeniedError
from app.core.permissions import Action, Module, Role
from app.models.user import User
from app.schemas.recruitment import UserMini
from app.schemas.onboarding import CodeFormat, CodeFormatOut, EmployeeRecordDefaults, EmployeeRecordIn, EmployeeRecordOut
from app.services import app_settings
from app.services.onboarding import codes, workflow
from app.services.permissions import has_permission

router = APIRouter(prefix="/onboarding")
settings_router = APIRouter(prefix="/settings", tags=["Settings"])


@router.get("/users", response_model=list[UserMini], summary="Active users with onboarding access (technical leads, facilitators)")
def onboarding_users(db: DB, _: User = CanView):
    roles = [r.value for r in Role if has_permission(db, r.value, Module.ONBOARDING, Action.VIEW)]
    return db.scalars(select(User).where(User.is_active.is_(True), User.role.in_(roles)).order_by(User.full_name)).all()


@router.get("/employee-code/next", summary="Preview the next employee code")
def next_code(db: DB, _: User = CanView, year: int | None = Query(None, ge=2000, le=2100)):
    return {"employee_code": codes.next_code(db, year=year)}


@router.get("/{onboarding_id}/employee-record", response_model=EmployeeRecordDefaults,
            summary="Values to pre-fill the employee record form (from the joiner, offer and project tagging)")
def record_defaults(onboarding_id: int, db: DB, user: User = CanCreate):
    onb = get_joiner(db, user, onboarding_id)
    first, _sep, last = onb.full_name.partition(" ")
    return EmployeeRecordDefaults(
        employee_code=codes.next_code(db, year=onb.joining_date.year), first_name=first, last_name=last, email=onb.email,
        phone=onb.phone, date_of_birth=onb.date_of_birth, gender=onb.gender, department_id=onb.department_id,
        designation_id=workflow.designation_id_for(db, onb.designation), site_id=onb.site_id, project_id=onb.project_id,
        manager_id=onb.manager_id, joining_date=onb.joining_date)


@router.post("/{onboarding_id}/employee-record", response_model=EmployeeRecordOut, status_code=201,
             summary="Create the employee master record (and optionally a login with a temporary password)")
def create_record(onboarding_id: int, body: EmployeeRecordIn, db: DB, user: User = CanCreate):
    if not can(db, user, Action.CREATE, Module.EMPLOYEES):
        raise PermissionDeniedError("Creating employee records needs the employees 'create' permission.")
    if body.create_login and not can(db, user, Action.CREATE, Module.USERS):
        raise PermissionDeniedError("Creating logins needs the users 'create' permission.")
    onb = get_joiner(db, user, onboarding_id)
    result = workflow.create_employee_record(db, onb, body.model_dump(exclude={"create_login"}), user, create_login=body.create_login)
    db.commit()
    emp = result["employee"]
    return EmployeeRecordOut(employee_id=emp.id, employee_code=emp.employee_code, documents_copied=result["documents_copied"],
                             login_email=result["login_email"], temporary_password=result["temporary_password"])


# ---- Settings -> Employee codes --------------------------------------------------------
def _format_out(db, fmt: dict) -> CodeFormatOut:
    return CodeFormatOut(**fmt, example=codes.format_code(fmt, date.today().year, 1), next_code=codes.next_code(db, fmt=fmt))


@settings_router.get("/employee-code", response_model=CodeFormatOut)
def get_code_format(db: DB, user: CurrentUser):
    if not (can(db, user, Action.VIEW, Module.SETTINGS) or can(db, user, Action.VIEW)):
        raise PermissionDeniedError("You don't have access to this setting.")
    return _format_out(db, app_settings.get(db, codes.KEY))


@settings_router.put("/employee-code", response_model=CodeFormatOut)
def put_code_format(body: CodeFormat, db: DB, user: User = Depends(require_permission(Module.SETTINGS, Action.UPDATE))):
    try:
        fmt = codes.validate_format(body.model_dump())
    except ValueError as exc:
        raise AppError(str(exc), code="invalid_format") from exc
    saved = app_settings.put(db, codes.KEY, fmt, user_id=user.id)
    db.commit()
    return _format_out(db, saved)
