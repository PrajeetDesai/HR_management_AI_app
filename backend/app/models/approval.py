"""
Generic approval workflow tables.

ApprovalWorkflow  - a reusable template, e.g. "leave_request": a list of
                    steps, each resolved to an approver at submit time.
ApprovalRequest   - one instance (a specific leave request) pointing at the
                    business entity by (entity_type, entity_id).
ApprovalStep      - the concrete approver chain for one request, in order.
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.encryption import EncryptedJSON
from app.db.base import Base, TimestampMixin


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class StepStatus(StrEnum):
    WAITING = "waiting"  # not yet this step's turn
    PENDING = "pending"  # current step, awaiting action
    APPROVED = "approved"
    REJECTED = "rejected"
    SKIPPED = "skipped"


class ApproverType(StrEnum):
    REPORTING_MANAGER = "reporting_manager"  # requester's manager
    SKIP_LEVEL_MANAGER = "skip_level_manager"  # manager's manager
    ROLE = "role"  # any user holding a role (e.g. "hr")
    USER = "user"  # a specific user id
    # A user id supplied by the calling module at submit time, looked up by
    # approver_value in `approver_context` - e.g. {"hiring_manager": 7}.
    CONTEXT = "context"


class ApprovalWorkflow(TimestampMixin, Base):
    __tablename__ = "approval_workflows"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(60), unique=True, index=True)  # e.g. "leave_request"
    name: Mapped[str] = mapped_column(String(150))
    module: Mapped[str] = mapped_column(String(40))
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # [{"name": "Manager", "approver_type": "reporting_manager"},
    #  {"name": "HR", "approver_type": "role", "approver_value": "hr"}]
    steps: Mapped[list[dict]] = mapped_column(JSON)


class ApprovalRequest(TimestampMixin, Base):
    __tablename__ = "approval_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int] = mapped_column(ForeignKey("approval_workflows.id"), index=True)
    module: Mapped[str] = mapped_column(String(40), index=True)
    entity_type: Mapped[str] = mapped_column(String(60))
    entity_id: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(200))
    payload: Mapped[dict | None] = mapped_column(EncryptedJSON)  # snapshot of what is being approved (amounts, reasons)
    requested_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(12), default=ApprovalStatus.PENDING, index=True)
    current_step: Mapped[int] = mapped_column(Integer, default=1)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    workflow: Mapped[ApprovalWorkflow] = relationship(lazy="joined")
    steps: Mapped[list[ApprovalStep]] = relationship(
        back_populates="request", order_by="ApprovalStep.step_order", cascade="all, delete-orphan", lazy="selectin"
    )


class ApprovalStep(Base):
    __tablename__ = "approval_steps"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("approval_requests.id", ondelete="CASCADE"), index=True)
    step_order: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(100))
    approver_type: Mapped[str] = mapped_column(String(30))
    # Resolved approver: either a specific user, or "anyone with this role".
    approver_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    approver_role: Mapped[str | None] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(10), default=StepStatus.WAITING, index=True)
    comments: Mapped[str | None] = mapped_column(Text)
    acted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    acted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    request: Mapped[ApprovalRequest] = relationship(back_populates="steps")
