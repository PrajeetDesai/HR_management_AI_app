"""Approval workflow endpoints (generic - used by every module)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.api.deps import DB, require_permission, require_roles
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.permissions import Action, Module, Role
from app.models.approval import ApprovalRequest, ApprovalWorkflow, ApproverType
from app.models.user import User
from app.schemas.common import Page
from app.schemas.misc import ApprovalDecision, ApprovalRequestOut, ApprovalSubmit, WorkflowCreate, WorkflowOut
from app.services import approval_engine as engine

router = APIRouter(prefix="/approvals", tags=["Approvals"])
CanView = Depends(require_permission(Module.APPROVALS, Action.VIEW))


def _paginate(db, stmt, page: int, page_size: int) -> Page:
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).unique().all()
    return Page(items=rows, total=total, page=page, page_size=page_size)


@router.get("/workflows", response_model=list[WorkflowOut])
def list_workflows(db: DB, _: User = CanView):
    return db.scalars(select(ApprovalWorkflow).order_by(ApprovalWorkflow.name)).all()


@router.post("/workflows", response_model=WorkflowOut, status_code=201)
def create_workflow(body: WorkflowCreate, db: DB, _: User = Depends(require_roles(Role.ADMIN, Role.HR))):
    if db.scalar(select(ApprovalWorkflow.id).where(ApprovalWorkflow.code == body.code)):
        raise ConflictError("A workflow with this code already exists.")
    for step in body.steps:
        if step.approver_type == ApproverType.USER and not (
                (step.approver_value or "").isdigit() and db.scalar(select(User.id).where(User.id == int(step.approver_value), User.is_active.is_(True)))):
            raise AppError(f"'{step.name}': choose an active user as the approver.", code="bad_approver")
        if step.approver_type == ApproverType.ROLE and step.approver_value not in {r.value for r in Role}:
            raise AppError(f"'{step.name}': choose a role as the approver.", code="bad_approver")
    wf = ApprovalWorkflow(code=body.code, name=body.name, module=body.module, description=body.description,
                          steps=[s.model_dump(mode="json") for s in body.steps])
    db.add(wf)
    db.commit()
    return wf


@router.get("/inbox", response_model=Page[ApprovalRequestOut], summary="Requests waiting for my decision")
def inbox(db: DB, user: User = CanView, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    return _paginate(db, engine.pending_for(db, user), page, page_size)


@router.get("/inbox/count")
def inbox_count(db: DB, user: User = CanView) -> dict[str, int]:
    stmt = engine.pending_for(db, user)
    return {"count": db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0}


@router.get("/mine", response_model=Page[ApprovalRequestOut], summary="Requests I submitted")
def my_requests(db: DB, user: User = CanView, status: str | None = None,
                page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    stmt = select(ApprovalRequest).where(ApprovalRequest.requested_by_id == user.id)
    if status:
        stmt = stmt.where(ApprovalRequest.status == status)
    return _paginate(db, stmt.order_by(ApprovalRequest.created_at.desc()), page, page_size)


@router.get("/{request_id}", response_model=ApprovalRequestOut)
def get_request(request_id: int, db: DB, user: User = CanView):
    req = engine.get_request(db, request_id)
    involved = req.requested_by_id == user.id or any(
        s.approver_user_id == user.id or (s.approver_user_id is None and s.approver_role == user.role)
        for s in req.steps
    )
    if not involved and user.role not in (Role.ADMIN, Role.HR):
        raise NotFoundError("Approval request not found")
    return req


@router.post("", response_model=ApprovalRequestOut, status_code=201, summary="Submit something for approval")
def submit(body: ApprovalSubmit, db: DB, user: User = Depends(require_permission(Module.APPROVALS, Action.CREATE))):
    if body.entity_type in engine.owned_entity_types():
        raise AppError("Please make this request from its own page (leave, claim, offer, exit …).", code="reserved_type")
    req = engine.submit(db, body.workflow_code, requester=user, entity_type=body.entity_type,
                        entity_id=body.entity_id, title=body.title, payload=body.payload)
    db.commit()
    return req


@router.post("/{request_id}/approve", response_model=ApprovalRequestOut)
def approve(request_id: int, body: ApprovalDecision, db: DB,
            user: User = Depends(require_permission(Module.APPROVALS, Action.APPROVE))):
    req = engine.approve(db, request_id, user, body.comment)
    db.commit()
    return req


@router.post("/{request_id}/reject", response_model=ApprovalRequestOut)
def reject(request_id: int, body: ApprovalDecision, db: DB,
           user: User = Depends(require_permission(Module.APPROVALS, Action.APPROVE))):
    req = engine.reject(db, request_id, user, body.comment or "")
    db.commit()
    return req


@router.post("/{request_id}/cancel", response_model=ApprovalRequestOut)
def cancel(request_id: int, db: DB, user: User = CanView):
    req = engine.cancel(db, request_id, user)
    db.commit()
    return req
