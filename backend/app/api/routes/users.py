"""User administration and the role/permission matrix."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.api.deps import DB, require_permission, require_roles
from app.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module, Role
from app.core.security import hash_password
from app.models.employee import Employee
from app.models.user import User
from app.schemas.auth import RolePermissionsUpdate, UserCreate, UserOut, UserUpdate
from app.schemas.common import Message, Page
from app.services.auth import normalize_email, revoke_all
from app.services.permissions import permissions_for_role, replace_role_permissions, seed_default_permissions
from app.services.search import words

router = APIRouter(tags=["Users & Roles"])
PRIVILEGED = {Role.ADMIN, Role.HR}


def _guard_privileged(actor: User, target_role: str | None) -> None:
    """Only Admins can create or modify Admin/HR accounts."""
    if target_role in PRIVILEGED and actor.role != Role.ADMIN:
        raise PermissionDeniedError("Only an Admin can manage Admin or HR accounts.")


@router.get("/users", response_model=Page[UserOut])
def list_users(
    db: DB,
    _: User = Depends(require_permission(Module.USERS, Action.VIEW)),
    search: str | None = Query(None, max_length=100),
    role: Role | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    stmt = select(User)
    if search:
        stmt = stmt.where(words(search, User.email, User.full_name))
    if role:
        stmt = stmt.where(User.role == role)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(User.full_name, User.id).offset((page - 1) * page_size).limit(page_size)).all()
    return Page(items=rows, total=total, page=page, page_size=page_size)


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserCreate, db: DB, actor: User = Depends(require_permission(Module.USERS, Action.CREATE))):
    _guard_privileged(actor, body.role)
    email = normalize_email(body.email)
    if db.scalar(select(User.id).where(User.email == email)):
        raise ConflictError("A user with this email already exists.")
    if body.employee_id and not db.get(Employee, body.employee_id):
        raise NotFoundError("Employee not found")
    if body.employee_id and db.scalar(select(User.id).where(User.employee_id == body.employee_id)):
        raise ConflictError("Another login is already linked to this employee.")
    user = User(email=email, full_name=body.full_name, role=body.role, employee_id=body.employee_id,
                hashed_password=hash_password(body.password))
    db.add(user)
    db.commit()
    return user


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserUpdate, db: DB,
                actor: User = Depends(require_permission(Module.USERS, Action.UPDATE))):
    user = db.get(User, user_id)
    if not user:
        raise NotFoundError("User not found")
    _guard_privileged(actor, user.role)
    _guard_privileged(actor, body.role)
    if user.id == actor.id and (body.role not in (None, actor.role) or body.is_active is False):
        raise AppError("You cannot change your own role or deactivate yourself.")
    data = body.model_dump(exclude_unset=True)
    if data.get("employee_id"):
        if not db.get(Employee, data["employee_id"]):
            raise NotFoundError("Employee not found")
        if db.scalar(select(User.id).where(User.employee_id == data["employee_id"], User.id != user.id)):
            raise ConflictError("Another login is already linked to this employee.")
    for field, value in data.items():
        if value is not None or field == "employee_id":
            setattr(user, field, value)
    if body.is_active is False:
        revoke_all(db, user.id)  # signs them out everywhere, for good
    db.commit()
    return user


@router.post("/users/{user_id}/unlock", response_model=Message)
def unlock_user(user_id: int, db: DB, actor: User = Depends(require_permission(Module.USERS, Action.UPDATE))):
    user = db.get(User, user_id)
    if not user:
        raise NotFoundError("User not found")
    _guard_privileged(actor, user.role)
    user.locked_until = None
    user.failed_login_attempts = 0
    db.commit()
    return Message(detail="Account unlocked")


# ---- Roles & permissions ---------------------------------------------------
@router.get("/roles", summary="Roles, modules, actions and the current permission matrix")
def get_roles(db: DB, _: User = Depends(require_permission(Module.SETTINGS, Action.VIEW))):
    return {
        "roles": [r.value for r in Role],
        "modules": [m.value for m in Module],
        "actions": [a.value for a in Action],
        "matrix": {r.value: permissions_for_role(db, r.value) for r in Role},
    }


@router.put("/roles/{role}/permissions", response_model=Message)
def update_role_permissions(role: Role, body: RolePermissionsUpdate, db: DB,
                            _: User = Depends(require_roles(Role.ADMIN))):
    try:
        replace_role_permissions(db, role.value, body.permissions)
    except ValueError as exc:
        raise AppError(str(exc)) from exc
    db.commit()
    return Message(detail=f"Permissions for {role.value} updated")


@router.post("/roles/reset-defaults", response_model=Message)
def reset_role_permissions(db: DB, _: User = Depends(require_roles(Role.ADMIN))):
    seed_default_permissions(db, reset=True)
    db.commit()
    return Message(detail="Permissions reset to defaults")
