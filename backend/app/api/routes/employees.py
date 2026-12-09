"""Employee master CRUD + lookup tables (departments, designations, sites, projects)."""
from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import asc, desc, func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import DB, CurrentUser, require_permission
from app.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module
from app.models.analytics import RoleChange
from app.models.employee import Department, Designation, Employee, EmployeeStatus, Project, Site
from app.models.user import User
from app.schemas.common import Message, Page
from app.schemas.employee import (
    EmployeeCreate,
    EmployeeListItem,
    EmployeeOut,
    EmployeeUpdate,
    LookupCreate,
    LookupOut,
    PhotoOut,
)
from app.services import audit, photos, privacy
from app.services import employees as employee_service
from app.services.access_scope import can_view_employee, scope_employee_query
from app.services.permissions import has_permission
from app.services.search import words

router = APIRouter(tags=["Employees"])

LOOKUPS = {"departments": Department, "designations": Designation, "sites": Site, "projects": Project}
SORTABLE = {
    "employee_code": Employee.employee_code,
    "name": Employee.first_name,
    "joining_date": Employee.joining_date,
    "status": Employee.status,
    "email": Employee.email,
}


# ---- Lookups ---------------------------------------------------------------
@router.get("/lookups", summary="All lookup lists for dropdowns")
def get_lookups(db: DB, _: CurrentUser) -> dict[str, list[LookupOut]]:
    return {key: [LookupOut.model_validate(r) for r in db.scalars(select(model).order_by(model.name))]
            for key, model in LOOKUPS.items()}


@router.post("/lookups/{kind}", response_model=LookupOut, status_code=201)
def create_lookup(kind: Literal["departments", "designations", "sites", "projects"], body: LookupCreate, db: DB,
                  _: User = Depends(require_permission(Module.EMPLOYEES, Action.CREATE))):
    model = LOOKUPS[kind]
    obj = model(name=body.name, code=body.code)
    db.add(obj)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(f"That {kind[:-1]} already exists.") from exc
    return obj


# ---- Employees -------------------------------------------------------------
_validate_refs = employee_service.validate_refs


def _get_visible(db, user: User, employee_id: int) -> Employee:
    emp = db.get(Employee, employee_id)
    if emp is None or not can_view_employee(db, user, employee_id):
        raise NotFoundError("Employee not found")  # 404, not 403: don't reveal existence
    return emp


@router.get("/employees", response_model=Page[EmployeeListItem])
def list_employees(
    db: DB,
    user: User = Depends(require_permission(Module.EMPLOYEES, Action.VIEW)),
    search: str | None = Query(None, max_length=100, description="Name, code or email"),
    status: EmployeeStatus | None = None,
    department_id: int | None = None,
    site_id: int | None = None,
    project_id: int | None = None,
    manager_id: int | None = None,
    working: bool = Query(False, description="Only people who work here now (active or on notice)"),
    joined_from: date | None = None,
    joined_to: date | None = None,
    sort: str = Query("employee_code", max_length=30, description=f"One of: {', '.join(SORTABLE)}"),
    order: Literal["asc", "desc"] = "asc",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    stmt = scope_employee_query(db, user, select(Employee))
    if search:
        stmt = stmt.where(words(search, Employee.first_name, Employee.last_name, Employee.employee_code, Employee.email))
    filters = {"status": status, "department_id": department_id, "site_id": site_id,
               "project_id": project_id, "manager_id": manager_id}
    for field, value in filters.items():
        if value is not None:
            stmt = stmt.where(getattr(Employee, field) == value)
    if working:
        stmt = stmt.where(Employee.status != EmployeeStatus.EXITED, Employee.anonymized.is_(False))
    if joined_from:
        stmt = stmt.where(Employee.joining_date >= joined_from)
    if joined_to:
        stmt = stmt.where(Employee.joining_date <= joined_to)

    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    column = SORTABLE.get(sort, Employee.employee_code)
    stmt = stmt.order_by(asc(column) if order == "asc" else desc(column), Employee.id)
    rows = db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).unique().all()
    return Page(items=rows, total=total, page=page, page_size=page_size)


@router.get("/employees/{employee_id}", response_model=EmployeeOut)
def get_employee(
    employee_id: int, db: DB,
    user: User = Depends(require_permission(Module.EMPLOYEES, Action.VIEW)),
    reveal: bool = Query(False, description="Return unmasked Aadhaar/PAN/bank/salary (needs view_sensitive)"),
):
    emp = _get_visible(db, user, employee_id)
    if reveal:
        if not has_permission(db, user.role, Module.EMPLOYEES, Action.VIEW_SENSITIVE):
            raise PermissionDeniedError("You don't have permission to view sensitive data.")
        audit.log_event(db, "view_sensitive", "employees", emp.id)  # DPDP: who saw what, when
        db.commit()
    return EmployeeOut.build(emp, reveal=reveal)


@router.post("/employees", response_model=EmployeeOut, status_code=201)
def create_employee(body: EmployeeCreate, db: DB,
                    user: User = Depends(require_permission(Module.EMPLOYEES, Action.CREATE))):
    emp = employee_service.create_employee(db, body.model_dump())
    db.commit()
    return EmployeeOut.build(emp, reveal=False)  # unmasking only via the audited ?reveal=true


@router.patch("/employees/{employee_id}", response_model=EmployeeOut)
def update_employee(employee_id: int, body: EmployeeUpdate, db: DB,
                    user: User = Depends(require_permission(Module.EMPLOYEES, Action.UPDATE))):
    emp = _get_visible(db, user, employee_id)
    data = body.model_dump(exclude_unset=True)
    sensitive = set(Employee.__audit_sensitive__)
    if sensitive & data.keys() and not has_permission(db, user.role, Module.EMPLOYEES, Action.VIEW_SENSITIVE):
        raise PermissionDeniedError("You don't have permission to edit sensitive fields.")
    _validate_refs(db, data, employee_id=emp.id)
    if "email" in data and data["email"]:
        data["email"] = data["email"].lower()
        if db.scalar(select(Employee.id).where(Employee.email == data["email"], Employee.id != emp.id)):
            raise ConflictError("Another employee already uses this email.")
    if data.get("status") == EmployeeStatus.EXITED and not (data.get("exit_date") or emp.exit_date):
        data["exit_date"] = date.today()
    if "last_name" in data and data["last_name"] is None:
        data["last_name"] = ""
    if "designation_id" in data and emp.designation_id is not None and data["designation_id"] not in (None, emp.designation_id):
        db.add(RoleChange(employee_id=emp.id, from_designation_id=emp.designation_id, to_designation_id=data["designation_id"],
                          effective_date=date.today(), created_by_id=user.id))  # promotion history (analytics)
    for field, value in data.items():
        if value is not None or field not in ("first_name", "email", "joining_date", "status"):  # these can be changed but not cleared
            setattr(emp, field, value)
    if emp.date_of_birth and emp.date_of_birth >= emp.joining_date:
        raise AppError("Date of birth must be before joining date", code="bad_dates")
    if emp.exit_date and emp.exit_date < emp.joining_date:
        raise AppError("The exit date can't be before the joining date", code="bad_dates")
    db.commit()
    db.refresh(emp)
    return EmployeeOut.build(emp, reveal=False)  # unmasking only via the audited ?reveal=true


# ---- Profile photos ----------------------------------------------------------
PHOTO_BODY = photos.MAX_PHOTO_BYTES + 256 * 1024


def _photo_target(db, user: User, employee_id: int) -> Employee:
    """Everyone may change their own photo; changing someone else's needs the right to update employees."""
    emp = _get_visible(db, user, employee_id)
    if emp.anonymized:
        raise AppError("This employee's personal data has been erased.", code="erased")
    if user.employee_id != emp.id and not has_permission(db, user.role, Module.EMPLOYEES, Action.UPDATE):
        raise PermissionDeniedError("You can change your own photo. HR can change anyone's.")
    return emp


@router.post("/employees/{employee_id}/photo", response_model=PhotoOut, max_body_size=PHOTO_BODY,
             summary="Upload a profile photo (JPG, PNG or WebP, up to 5 MB): your own, or anyone's with the right to update employees")
def upload_photo(employee_id: int, db: DB, user: CurrentUser, file: UploadFile = File(...)):
    emp = _photo_target(db, user, employee_id)
    old = photos.replace(emp, file)
    db.commit()
    photos.discard(old)
    return PhotoOut(photo_url=emp.photo_url)


@router.delete("/employees/{employee_id}/photo", response_model=PhotoOut, summary="Remove a profile photo")
def delete_photo(employee_id: int, db: DB, user: CurrentUser):
    emp = _photo_target(db, user, employee_id)
    old = photos.remove(emp)
    db.commit()
    photos.discard(old)
    return PhotoOut(photo_url=None)


@router.get("/employees/{employee_id}/photo", response_class=FileResponse,
            summary="A profile photo, through the signed link in photo_url (the link itself is the permission)")
def get_photo(employee_id: int, db: DB, v: str = Query(max_length=32), exp: int = Query(), sig: str = Query(max_length=64)):
    return FileResponse(photos.check_link(db.get(Employee, employee_id), v, exp, sig), media_type="image/jpeg")


@router.delete("/employees/{employee_id}", response_model=Message)
def delete_employee(employee_id: int, db: DB,
                    user: User = Depends(require_permission(Module.EMPLOYEES, Action.DELETE))):
    """Hard delete - intended for records created by mistake. For leavers, set
    status to 'exited' instead; for DPDP erasure use /privacy requests."""
    emp = _get_visible(db, user, employee_id)
    if db.scalar(select(func.count()).select_from(Employee).where(Employee.manager_id == emp.id)):
        raise ConflictError("Reassign this employee's direct reports before deleting.")
    if privacy.has_payroll_records(db, emp.id):
        raise ConflictError("This employee has payroll records, which must be kept by law. Set the status to exited instead.")
    privacy.delete_employee_files(db, emp.id)  # files from every module; rows cascade in the DB
    db.delete(emp)
    db.commit()
    return Message(detail="Employee deleted")
