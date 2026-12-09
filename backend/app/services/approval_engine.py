"""
Generic approval workflow engine.

Any module can route something for approval in three lines:

    from app.services import approval_engine as approvals

    req = approvals.submit(db, "leave_request", requester=user,
                           entity_type="leave", entity_id=leave.id,
                           title="Leave: 3 days", payload={...})

and react to the outcome by registering a hook once at import time:

    @approvals.on_decision("leave_request", "leave")
    def _leave_decided(db, request): ...   # request.status is approved/rejected/cancelled

Lifecycle:
    submit  -> approver chain is resolved from the workflow's step templates
               (reporting manager, skip-level, any user with a role, a user).
               Steps whose approver would be the requester are SKIPPED (no
               self-approval). If every step is skipped, auto-approve.
    approve -> current step approved; next step becomes PENDING, or the
               request is APPROVED when there are no more steps.
    reject  -> comment required; request REJECTED, remaining steps SKIPPED.
    cancel  -> requester withdraws a pending request (hooks run too, so the
               owning module can put its record back to draft).

Each transition notifies the people involved and is audit-logged
automatically (the tables are audited models).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.core.permissions import Role
from app.db.base import utcnow
from app.models.approval import (
    ApprovalRequest,
    ApprovalStatus,
    ApprovalStep,
    ApprovalWorkflow,
    ApproverType,
    StepStatus,
)
from app.models.employee import Employee
from app.models.user import User
from app.services import notifications

logger = logging.getLogger(__name__)

DecisionHook = Callable[[Session, ApprovalRequest], None]
_hooks: dict[tuple[str, str], list[DecisionHook]] = {}


def on_decision(workflow_code: str, entity_type: str) -> Callable[[DecisionHook], DecisionHook]:
    """Decorator: run `fn(db, request)` when a request of this workflow about this kind of record is
    approved, rejected or cancelled. The entity type then belongs to that module: requests about it
    can't be made from the general Approvals page."""

    def register(fn: DecisionHook) -> DecisionHook:
        _hooks.setdefault((workflow_code, entity_type), []).append(fn)
        return fn

    return register


def owned_entity_types() -> set[str]:
    return {entity_type for _, entity_type in _hooks}


def _run_hooks(db: Session, request: ApprovalRequest) -> None:
    for hook in _hooks.get((request.workflow.code, request.entity_type), []):
        hook(db, request)


# ---------------------------------------------------------------------------
# Approver resolution
# ---------------------------------------------------------------------------
def _user_for_employee(db: Session, employee_id: int | None) -> User | None:
    if employee_id is None:
        return None
    return db.scalar(select(User).where(User.employee_id == employee_id, User.is_active.is_(True)))


def _manager_employee_id(db: Session, employee_id: int | None) -> int | None:
    if employee_id is None:
        return None
    return db.scalar(select(Employee.manager_id).where(Employee.id == employee_id))


def _resolve_step(db: Session, template: dict[str, Any], requester: User,
                  context: dict[str, Any] | None = None) -> tuple[int | None, str | None]:
    """Return (approver_user_id, approver_role) for one step template.

    Manager-type and context steps fall back to the HR role when no suitable
    active user exists, so a request can never get stuck unroutable.
    """
    kind = template.get("approver_type")
    value = template.get("approver_value")
    if kind == ApproverType.REPORTING_MANAGER:
        mgr = _user_for_employee(db, _manager_employee_id(db, requester.employee_id))
        return (mgr.id, None) if mgr else (None, Role.HR.value)
    if kind == ApproverType.SKIP_LEVEL_MANAGER:
        mgr_emp = _manager_employee_id(db, requester.employee_id)
        skip = _user_for_employee(db, _manager_employee_id(db, mgr_emp))
        return (skip.id, None) if skip else (None, Role.HR.value)
    if kind == ApproverType.ROLE:
        if value not in {r.value for r in Role}:
            raise AppError(f"Workflow step has invalid role '{value}'")
        return None, value
    if kind == ApproverType.USER:
        return int(value), None
    if kind == ApproverType.CONTEXT:
        user_id = (context or {}).get(value)
        user = db.get(User, int(user_id)) if user_id else None
        return (user.id, None) if user and user.is_active else (None, Role.HR.value)
    raise AppError(f"Unknown approver type '{kind}'")


def _can_act(step: ApprovalStep, user: User) -> bool:
    if step.approver_user_id is not None:
        return step.approver_user_id == user.id
    return step.approver_role == user.role


def _approver_user_ids(db: Session, step: ApprovalStep) -> set[int]:
    if step.approver_user_id:
        return {step.approver_user_id}
    return set(db.scalars(select(User.id).where(User.role == step.approver_role, User.is_active.is_(True))))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def get_workflow(db: Session, code: str) -> ApprovalWorkflow:
    wf = db.scalar(select(ApprovalWorkflow).where(ApprovalWorkflow.code == code, ApprovalWorkflow.is_active.is_(True)))
    if not wf:
        raise NotFoundError(f"Approval workflow '{code}' not found or inactive")
    if not wf.steps:
        raise AppError(f"Approval workflow '{code}' has no steps")
    return wf


def submit(
    db: Session,
    workflow_code: str,
    *,
    requester: User,
    entity_type: str,
    entity_id: str | int,
    title: str,
    payload: dict[str, Any] | None = None,
    approver_context: dict[str, Any] | None = None,
) -> ApprovalRequest:
    """`approver_context` supplies user ids for "context" steps, e.g. {"hiring_manager": 7}."""
    wf = get_workflow(db, workflow_code)
    request = ApprovalRequest(
        workflow=wf,
        module=wf.module,
        entity_type=entity_type,
        entity_id=str(entity_id),
        title=title,
        payload=payload,
        requested_by_id=requester.id,
        status=ApprovalStatus.PENDING,
    )
    first_pending: ApprovalStep | None = None
    for order, template in enumerate(wf.steps, start=1):
        user_id, role = _resolve_step(db, template, requester, approver_context)
        step = ApprovalStep(
            step_order=order,
            name=template.get("name") or f"Step {order}",
            approver_type=template["approver_type"],
            approver_user_id=user_id,
            approver_role=role,
            status=StepStatus.WAITING,
        )
        if user_id == requester.id:  # no self-approval
            step.status = StepStatus.SKIPPED
            step.comments = "Skipped: approver is the requester"
        elif first_pending is None:
            step.status = StepStatus.PENDING
            first_pending = step
        request.steps.append(step)

    db.add(request)
    db.flush()

    if first_pending is None:
        _finish(db, request, ApprovalStatus.APPROVED)
    else:
        request.current_step = first_pending.step_order
        _notify_approvers(db, request, first_pending)
    logger.info("Approval submitted", extra={"approval_id": request.id, "workflow": workflow_code})
    return request


def get_request(db: Session, request_id: int) -> ApprovalRequest:
    req = db.get(ApprovalRequest, request_id)
    if not req:
        raise NotFoundError("Approval request not found")
    return req


def current_step(request: ApprovalRequest) -> ApprovalStep | None:
    return next((s for s in request.steps if s.status == StepStatus.PENDING), None)


def approve(db: Session, request_id: int, actor: User, comment: str | None = None) -> ApprovalRequest:
    return _decide(db, request_id, actor, approve=True, comment=comment)


def reject(db: Session, request_id: int, actor: User, comment: str) -> ApprovalRequest:
    if not comment or not comment.strip():
        raise AppError("A comment is required when rejecting", code="comment_required")
    return _decide(db, request_id, actor, approve=False, comment=comment)


def cancel(db: Session, request_id: int, actor: User) -> ApprovalRequest:
    req = get_request(db, request_id)
    if req.requested_by_id != actor.id and actor.role != Role.ADMIN:
        raise PermissionDeniedError("Only the requester can cancel this request")
    if req.status != ApprovalStatus.PENDING:
        raise AppError("Only pending requests can be cancelled")
    for step in req.steps:
        if step.status in (StepStatus.PENDING, StepStatus.WAITING):
            step.status = StepStatus.SKIPPED
    req.status = ApprovalStatus.CANCELLED
    req.completed_at = utcnow()
    db.flush()
    _run_hooks(db, req)
    return req


def _decide(db: Session, request_id: int, actor: User, *, approve: bool, comment: str | None) -> ApprovalRequest:
    req = get_request(db, request_id)
    if req.status != ApprovalStatus.PENDING:
        raise AppError(f"This request is already {req.status}", code="not_pending")
    if req.requested_by_id == actor.id:
        raise PermissionDeniedError("You cannot act on your own request")
    step = current_step(req)
    if step is None:  # defensive: inconsistent data
        raise AppError("Request has no pending step")
    # Admins may act on any step as an override; it is recorded in the comment.
    is_override = not _can_act(step, actor) and actor.role == Role.ADMIN
    if not _can_act(step, actor) and not is_override:
        raise PermissionDeniedError("You are not the approver for the current step")

    step.acted_by_id = actor.id
    step.acted_at = utcnow()
    step.comments = (f"[Admin override] {comment or ''}".strip() if is_override else comment)

    if not approve:
        step.status = StepStatus.REJECTED
        for s in req.steps:
            if s.status == StepStatus.WAITING:
                s.status = StepStatus.SKIPPED
        _finish(db, req, ApprovalStatus.REJECTED)
        return req

    step.status = StepStatus.APPROVED
    nxt = next((s for s in req.steps if s.status == StepStatus.WAITING), None)
    if nxt is None:
        _finish(db, req, ApprovalStatus.APPROVED)
    else:
        nxt.status = StepStatus.PENDING
        req.current_step = nxt.step_order
        db.flush()
        _notify_approvers(db, req, nxt)
    return req


def _finish(db: Session, req: ApprovalRequest, outcome: ApprovalStatus) -> None:
    req.status = outcome
    req.completed_at = utcnow()
    db.flush()
    _run_hooks(db, req)
    notifications.notify(
        db,
        [req.requested_by_id],
        f"Request {outcome.value}: {req.title}",
        f"Your request '{req.title}' was {outcome.value}.",
        link=f"/approvals/{req.id}",
        category="success" if outcome == ApprovalStatus.APPROVED else "warning",
    )


def _notify_approvers(db: Session, req: ApprovalRequest, step: ApprovalStep) -> None:
    notifications.notify(
        db,
        _approver_user_ids(db, step),
        f"Approval needed: {req.title}",
        f"'{req.title}' is waiting for your approval ({step.name}).",
        link=f"/approvals/{req.id}",
        category="approval",
    )


def pending_for(db: Session, user: User):
    """Select statement for requests whose *current* step this user can act on."""
    return (
        select(ApprovalRequest)
        .join(ApprovalStep, ApprovalStep.request_id == ApprovalRequest.id)
        .where(
            ApprovalRequest.status == ApprovalStatus.PENDING,
            ApprovalStep.status == StepStatus.PENDING,
            ApprovalRequest.requested_by_id != user.id,
            or_(ApprovalStep.approver_user_id == user.id,
                (ApprovalStep.approver_user_id.is_(None)) & (ApprovalStep.approver_role == user.role)),
        )
        .order_by(ApprovalRequest.created_at.desc())
    )
