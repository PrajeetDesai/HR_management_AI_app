"""Schemas for approvals, audit, notifications, documents, privacy and AI."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from app.core.permissions import Module
from app.models.approval import ApproverType
from app.schemas.common import LongText, ORMModel, SafeStr


# ---- Approvals --------------------------------------------------------------
class WorkflowStepDef(BaseModel):
    name: SafeStr
    approver_type: ApproverType
    approver_value: str | None = Field(None, max_length=60)  # role name or user id


class WorkflowCreate(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{2,59}$")
    name: SafeStr
    module: Module
    description: LongText | None = None
    steps: list[WorkflowStepDef] = Field(min_length=1, max_length=10)


class WorkflowOut(ORMModel):
    id: int
    code: str
    name: str
    module: str
    description: str | None
    is_active: bool
    steps: list[dict[str, Any]]


class ApprovalStepOut(ORMModel):
    id: int
    step_order: int
    name: str
    approver_type: str
    approver_user_id: int | None
    approver_role: str | None
    status: str
    comments: str | None
    acted_by_id: int | None
    acted_at: datetime | None


class ApprovalRequestOut(ORMModel):
    id: int
    workflow_id: int
    module: str
    entity_type: str
    entity_id: str
    title: str
    payload: dict | None
    requested_by_id: int
    status: str
    current_step: int
    created_at: datetime
    completed_at: datetime | None
    steps: list[ApprovalStepOut]


PayloadValue = LongText | int | float | bool | None


class ApprovalSubmit(BaseModel):
    workflow_code: str = Field(max_length=60)
    entity_type: str = Field(pattern=r"^[a-z][a-z0-9_]{1,39}$")
    entity_id: str = Field(min_length=1, max_length=60)
    title: SafeStr
    payload: dict[Annotated[str, Field(max_length=60)], PayloadValue] | None = Field(None, max_length=30)


class ApprovalDecision(BaseModel):
    comment: LongText | None = None


# ---- Audit ------------------------------------------------------------------
class AuditLogOut(ORMModel):
    id: int
    timestamp: datetime
    user_id: int | None
    user_email: str | None
    action: str
    entity_type: str
    entity_id: str | None
    old_values: dict | None
    new_values: dict | None
    ip_address: str | None


# ---- Notifications ----------------------------------------------------------
class NotificationOut(ORMModel):
    id: int
    title: str
    body: str
    category: str
    link: str | None
    is_read: bool
    created_at: datetime


class MarkRead(BaseModel):
    ids: list[int] | None = Field(None, max_length=500)  # None = mark all


# ---- Documents --------------------------------------------------------------
class DocumentOut(ORMModel):
    id: int
    employee_id: int
    category: str
    original_filename: str
    content_type: str
    size_bytes: int
    uploaded_by_id: int | None
    created_at: datetime


# ---- Privacy (DPDP) ---------------------------------------------------------
class ConsentUpdate(BaseModel):
    purpose: str = Field(max_length=60)
    granted: bool
    notice_version: str = Field("1.1", max_length=20)


class DataRequestCreate(BaseModel):
    employee_id: int | None = None  # defaults to the caller's own record
    request_type: Literal["export", "erasure", "correction"]
    reason: LongText | None = None


class DataRequestResolve(BaseModel):
    action: Literal["complete", "reject"]
    note: LongText | None = None


class DataRequestOut(ORMModel):
    id: int
    employee_id: int
    request_type: str
    status: str
    reason: str | None
    resolution_note: str | None
    requested_by_id: int | None
    handled_by_id: int | None
    created_at: datetime
    completed_at: datetime | None


# ---- AI ---------------------------------------------------------------------
class GenerateTextRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=20000)
    system: str | None = Field(None, max_length=5000)
    max_tokens: int | None = Field(None, ge=16, le=16000)


class GenerateTextResponse(BaseModel):
    provider: str
    text: str


class ClientError(BaseModel):
    """An error a page ran into. The page shortens the texts to these sizes."""
    message: str = Field(max_length=300)
    page: str = Field("", max_length=200)
    source: str = Field("", max_length=300)
    stack: str = Field("", max_length=2000)
