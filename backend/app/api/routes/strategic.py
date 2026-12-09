"""
Strategic records (8.1, 8.2, 8.5 - 8.7): one simple register per kind with notes, owner, status and due date.
Planning-type kinds use the workforce_planning module; people-type kinds use employee_relations.
"""
from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DB, CurrentUser
from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module
from app.models.relations import StrategicItem, StrategicNote
from app.models.user import User
from app.schemas.common import LongText, SafeStr
from app.services.access_scope import reporting_line_ids
from app.services.permissions import has_permission

router = APIRouter(prefix="/strategic", tags=["Strategic"])
KINDS = {"stakeholder": Module.WORKFORCE_PLANNING, "plan": Module.WORKFORCE_PLANNING, "decision": Module.WORKFORCE_PLANNING,
         "retention_strategy": Module.EMPLOYEE_RELATIONS, "conflict": Module.EMPLOYEE_RELATIONS}
PRIVATE = {"retention_strategy", "conflict"}  # about people: managers see only the records they own
Details = Annotated[dict[Annotated[str, Field(max_length=40)], Annotated[LongText, Field(max_length=2000)] | int | float | bool | None],
                    Field(max_length=15)]


def is_staff(db, user: User) -> bool:
    """HR/Admin, or a manager with a reporting line. Employees have employee_relations access for their own
    surveys, grievances and appraisals - never for people-related registers."""
    if user.role in ("admin", "hr"):
        return True
    return user.employee_id is not None and bool(reporting_line_ids(db, user.employee_id))


def _allowed(db, user: User, kind: str, action: Action) -> bool:
    module = KINDS[kind]
    return has_permission(db, user.role, module, action) and (module != Module.EMPLOYEE_RELATIONS or is_staff(db, user))


def _sees(user: User, i: StrategicItem) -> bool:
    return i.kind not in PRIVATE or user.role in ("admin", "hr") or i.owner_id == user.id


def _item(db, user: User, item_id: int, action: Action) -> StrategicItem:
    i = db.get(StrategicItem, item_id)
    if i is None or not _sees(user, i):
        raise NotFoundError("Record not found")
    _need(db, user, i.kind, action)
    return i


def _check_owner(db, kind: str, owner_id: int | None) -> None:
    if owner_id is None:
        return
    owner = db.get(User, owner_id)
    if owner is None or not owner.is_active:
        raise NotFoundError("Owner not found")
    if not _allowed(db, owner, kind, Action.VIEW):
        raise AppError(f"{owner.full_name} has no access to these records, so can't own one.", code="no_access")


def _need(db, user: User, kind: str, action: Action) -> None:
    if kind not in KINDS:
        raise AppError("Unknown record type", code="bad_kind")
    if not _allowed(db, user, kind, action):
        raise PermissionDeniedError("You don't have access to these records.")


def item_out(i: StrategicItem) -> dict:
    return {"id": i.id, "kind": i.kind, "title": i.title, "description": i.description, "status": i.status, "due_date": i.due_date,
            "overdue": bool(i.due_date and i.due_date < date.today() and i.status not in ("done", "cancelled")),
            "owner": {"id": i.owner.id, "full_name": i.owner.full_name} if i.owner else None, "details": i.details or {},
            "notes": [{"id": n.id, "body": n.body, "author": n.author.full_name if n.author else None, "created_at": n.created_at} for n in i.notes],
            "created_at": i.created_at, "updated_at": i.updated_at}


@router.get("/kinds", summary="Which registers you can see")
def kinds(db: DB, user: CurrentUser):
    return [{"kind": k, "can_edit": _allowed(db, user, k, Action.CREATE)} for k in KINDS if _allowed(db, user, k, Action.VIEW)]


@router.get("/items")
def items(db: DB, user: CurrentUser, kind: str = Query(max_length=20), status: str | None = Query(None, max_length=15)):
    _need(db, user, kind, Action.VIEW)
    stmt = select(StrategicItem).where(StrategicItem.kind == kind)
    if kind in PRIVATE and user.role not in ("admin", "hr"):
        stmt = stmt.where(StrategicItem.owner_id == user.id)
    if status:
        stmt = stmt.where(StrategicItem.status == status)
    stmt = stmt.order_by(StrategicItem.due_date.is_(None), StrategicItem.due_date, StrategicItem.id.desc()).limit(500)
    return [item_out(i) for i in db.scalars(stmt).unique()]


class ItemIn(BaseModel):
    kind: str = Field(max_length=20)
    title: SafeStr = Field(max_length=200)
    description: LongText = ""
    owner_id: int | None = None
    status: str = Field("open", pattern="^(open|in_progress|on_hold|done|cancelled)$")
    due_date: date | None = None
    details: Details = Field(default_factory=dict)


@router.post("/items", status_code=201)
def create(body: ItemIn, db: DB, user: CurrentUser):
    _need(db, user, body.kind, Action.CREATE)
    _check_owner(db, body.kind, body.owner_id)
    i = StrategicItem(**body.model_dump())
    i.owner_id = body.owner_id or user.id
    db.add(i)
    db.commit()
    db.refresh(i)
    return item_out(i)


class ItemUpdate(BaseModel):
    title: SafeStr | None = Field(None, max_length=200)
    description: LongText | None = None
    owner_id: int | None = None
    status: str | None = Field(None, pattern="^(open|in_progress|on_hold|done|cancelled)$")
    due_date: date | None = None
    details: Details | None = None


def _editable(db, user: User, i: StrategicItem) -> None:
    if not (has_permission(db, user.role, KINDS[i.kind], Action.UPDATE) or (i.owner_id == user.id and has_permission(db, user.role, KINDS[i.kind], Action.CREATE))):
        raise PermissionDeniedError("Only the owner or HR can change this record.")


@router.patch("/items/{item_id}")
def update(item_id: int, body: ItemUpdate, db: DB, user: CurrentUser):
    i = _item(db, user, item_id, Action.VIEW)
    _editable(db, user, i)
    data = body.model_dump(exclude_unset=True)
    _check_owner(db, i.kind, data.get("owner_id"))
    for k, v in data.items():
        if v is not None or k == "due_date":
            setattr(i, k, v)
    db.commit()
    db.refresh(i)
    return item_out(i)


class NoteIn(BaseModel):
    body: LongText = Field(min_length=1)


@router.post("/items/{item_id}/notes", status_code=201)
def add_note(item_id: int, body: NoteIn, db: DB, user: CurrentUser):
    i = _item(db, user, item_id, Action.CREATE)
    if len(i.notes) >= 500:
        raise AppError("This record has too many notes. Start a new one.", code="too_many")
    db.add(StrategicNote(item_id=i.id, author_id=user.id, body=body.body))
    db.commit()
    db.refresh(i)
    return item_out(i)
