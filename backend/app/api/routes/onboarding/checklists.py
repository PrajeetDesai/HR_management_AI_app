"""Technical validation (2.2), IT coordination (2.5) and project tagging (2.6)."""
from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import DB
from app.api.routes.onboarding.common import (
    CanUpdate, CanView, can, get_joiner, get_or_404, joiner_out, require_technical,
)
from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module
from app.db.base import utcnow
from app.models.employee import Employee, Project, Site
from app.models.onboarding import OnboardingTask, TaskCategory, TaskStatus
from app.models.user import User
from app.schemas.onboarding import AssignmentUpdate, JoinerOut, TaskIn, TaskUpdate, TechnicalUpdate
from app.services import notifications
from app.services.onboarding import workflow
from app.services.permissions import has_permission

router = APIRouter(prefix="/onboarding")


def _task(db, user: User, task_id: int) -> OnboardingTask:
    task = get_or_404(db, OnboardingTask, task_id, "Checklist item")
    try:
        get_joiner(db, user, task.onboarding_id)
    except NotFoundError as exc:
        raise NotFoundError("Checklist item not found") from exc
    return task


def _guard_task(db, user: User, task: OnboardingTask) -> None:
    if task.category == TaskCategory.TECHNICAL:
        require_technical(db, user, task.onboarding)
    elif not can(db, user, Action.UPDATE):
        raise PermissionDeniedError("You don't have permission to update IT items.")


@router.post("/{onboarding_id}/tasks", response_model=JoinerOut, status_code=201, summary="Add a checklist item")
def add_task(onboarding_id: int, body: TaskIn, db: DB, user: User = CanView):
    onb = get_joiner(db, user, onboarding_id)
    workflow.ensure_in_progress(onb)
    if len(onb.tasks) >= 100:
        raise AppError("This checklist has too many items.", code="too_many")
    task = OnboardingTask(onboarding_id=onb.id, category=body.category, title=body.title,
                          sort_order=1 + max((t.sort_order for t in onb.tasks if t.category == body.category), default=-1))
    task.onboarding = onb
    _guard_task(db, user, task)
    db.add(task)
    db.commit()
    db.refresh(onb)
    return joiner_out(db, user, onb)


@router.patch("/tasks/{task_id}", response_model=JoinerOut, summary="Update a checklist item's status or notes")
def update_task(task_id: int, body: TaskUpdate, db: DB, user: User = CanView):
    task = _task(db, user, task_id)
    _guard_task(db, user, task)
    workflow.ensure_in_progress(task.onboarding)
    data = body.model_dump(exclude_unset=True)
    for k, v in data.items():
        if v is not None:
            setattr(task, k, v)
    if "status" in data:
        done = task.status in (TaskStatus.DONE, TaskStatus.NOT_APPLICABLE)
        task.done_at, task.done_by_id = (utcnow(), user.id) if done else (None, None)
    db.commit()
    onb = get_joiner(db, user, task.onboarding_id)
    db.refresh(onb)
    return joiner_out(db, user, onb)


@router.delete("/tasks/{task_id}", response_model=JoinerOut)
def delete_task(task_id: int, db: DB, user: User = CanUpdate):
    task = _task(db, user, task_id)
    onb_id = task.onboarding_id
    workflow.ensure_in_progress(task.onboarding)
    db.delete(task)
    db.commit()
    onb = get_joiner(db, user, onb_id)
    db.refresh(onb)
    return joiner_out(db, user, onb)


@router.patch("/{onboarding_id}/technical", response_model=JoinerOut, summary="Technical lead, result and remarks")
def update_technical(onboarding_id: int, body: TechnicalUpdate, db: DB, user: User = CanView):
    onb = get_joiner(db, user, onboarding_id)
    workflow.ensure_in_progress(onb)
    data = body.model_dump(exclude_unset=True)
    if "technical_lead_id" in data:
        if not can(db, user, Action.UPDATE):
            raise PermissionDeniedError("Only HR can assign the technical lead.")
        lead_id = data.pop("technical_lead_id")
        if lead_id is not None:
            lead = get_or_404(db, User, lead_id, "User")
            if not lead.is_active or not has_permission(db, lead.role, Module.ONBOARDING, Action.VIEW):
                raise AppError(f"{lead.full_name} has no access to onboarding, so can't be the technical lead.", code="no_access")
            if lead_id != onb.technical_lead_id and lead_id != user.id:
                notifications.notify(db, [lead_id], f"Technical validation: {onb.full_name}",
                                     f"You are the technical lead for {onb.full_name} ({onb.designation}). Complete the checklist and record your result.",
                                     link=f"/onboarding/{onb.id}", category="info")
        onb.technical_lead_id = lead_id
    if data:
        require_technical(db, user, onb)
        if data.get("tech_result") == "passed":
            open_items = [t.title for t in onb.tasks if t.category == TaskCategory.TECHNICAL
                          and t.status not in (TaskStatus.DONE, TaskStatus.NOT_APPLICABLE)]
            if open_items:
                raise AppError(f"Finish the technical checklist first: {', '.join(open_items)}.", code="checklist_open")
        if data.get("tech_result") == "failed" and not (data.get("tech_remarks") or onb.tech_remarks).strip():
            raise AppError("Add remarks explaining why technical validation failed.", code="remarks_required")
        for k, v in data.items():
            if v is not None:
                setattr(onb, k, v)
        if "tech_result" in data:
            onb.tech_reviewed_at = utcnow() if data["tech_result"] != "pending" else None
    db.commit()
    db.refresh(onb)
    return joiner_out(db, user, onb)


@router.patch("/{onboarding_id}/assignment", response_model=JoinerOut, summary="Assign project, site and manager")
def update_assignment(onboarding_id: int, body: AssignmentUpdate, db: DB, user: User = CanUpdate):
    onb = get_joiner(db, user, onboarding_id)
    workflow.ensure_in_progress(onb)
    data = body.model_dump()
    for field, model, label in (("project_id", Project, "Project"), ("site_id", Site, "Site"), ("manager_id", Employee, "Manager")):
        if data[field] is not None:
            get_or_404(db, model, data[field], label)
    if onb.employee_id and data["manager_id"] == onb.employee_id:
        raise AppError("A joiner can't be their own manager.", code="invalid_manager")
    onb.project_id, onb.site_id, onb.manager_id = data["project_id"], data["site_id"], data["manager_id"]
    if onb.employee:  # keep the employee master in step (audited)
        onb.employee.project_id, onb.employee.site_id, onb.employee.manager_id = onb.project_id, onb.site_id, onb.manager_id
    db.commit()
    db.refresh(onb)
    return joiner_out(db, user, onb)
