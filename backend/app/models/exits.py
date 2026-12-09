"""
Exit management tables (7.5 - 7.11).

ExitCase (one per departure) ──< ExitEvent (timeline), ExitClearance (it|finance|admin|manager), KTItem ──< KTDocument
         ──1 ExitInterview, FnfSettlement ; ──< ExitLetter (relieving|experience -> EmployeeDocument)
ExitLetterTemplate ; Contractor ──< ContractorDocument ; LabourLawUpdate
"""
from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import JSON, BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.encryption import EncryptedJSON, encrypted_part
from app.db.base import Base, TimestampMixin, utcnow


class ExitStatus(StrEnum):
    PENDING = "pending"      # resignation waiting for approval
    NOTICE = "notice"        # accepted, serving notice
    COMPLETED = "completed"  # settlement approved, employee exited
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


OPEN_STATUSES = (ExitStatus.PENDING, ExitStatus.NOTICE)
DEPARTMENTS = ("it", "finance", "admin", "manager")


class FnfStatus(StrEnum):
    DRAFT = "draft"
    PENDING = "pending"
    APPROVED = "approved"


class ExitCase(TimestampMixin, Base):
    __tablename__ = "ex_cases"
    __audit_sensitive__ = ("reason",)

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="resignation")  # resignation|termination|retirement|contract_end|death
    reason: Mapped[str] = mapped_column(Text, default="")
    resignation_date: Mapped[date] = mapped_column(Date)  # notice starts the day after
    notice_days: Mapped[int] = mapped_column(Integer)  # from the policy at the time of submission
    policy_last_day: Mapped[date] = mapped_column(Date)  # resignation_date + notice_days
    requested_last_day: Mapped[date | None] = mapped_column(Date)  # asked for by the employee
    last_working_day: Mapped[date] = mapped_column(Date, index=True)
    notice_waived: Mapped[bool] = mapped_column(Boolean, default=False)  # no recovery for a short notice
    gratuity_min_waived: Mapped[bool] = mapped_column(Boolean, default=False)  # death, disablement, fixed-term
    status: Mapped[str] = mapped_column(String(12), default=ExitStatus.PENDING, index=True)
    approval_request_id: Mapped[int | None] = mapped_column(ForeignKey("approval_requests.id", ondelete="SET NULL"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    employee = relationship("Employee", lazy="joined")
    events: Mapped[list[ExitEvent]] = relationship(cascade="all, delete-orphan", order_by="ExitEvent.id", lazy="selectin")
    clearances: Mapped[list[ExitClearance]] = relationship(back_populates="exit", cascade="all, delete-orphan",
                                                           order_by="ExitClearance.id", lazy="selectin")
    kt_items: Mapped[list[KTItem]] = relationship(cascade="all, delete-orphan", order_by="KTItem.id", lazy="selectin")
    interview: Mapped[ExitInterview | None] = relationship(back_populates="exit", cascade="all, delete-orphan", lazy="selectin")
    settlement: Mapped[FnfSettlement | None] = relationship(back_populates="exit", cascade="all, delete-orphan", lazy="selectin")
    letters: Mapped[list[ExitLetter]] = relationship(cascade="all, delete-orphan", order_by="ExitLetter.id", lazy="selectin")


class ExitEvent(Base):
    __tablename__ = "ex_events"
    __audit_enabled__ = False  # the timeline is itself a log of audited changes

    id: Mapped[int] = mapped_column(primary_key=True)
    exit_id: Mapped[int] = mapped_column(ForeignKey("ex_cases.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    title: Mapped[str] = mapped_column(String(150))
    text: Mapped[str] = mapped_column(Text, default="")
    tone: Mapped[str] = mapped_column(String(10), default="info")
    icon: Mapped[str] = mapped_column(String(40), default="clock")
    actor: Mapped[str] = mapped_column(String(150), default="")


class ExitClearance(TimestampMixin, Base):
    __tablename__ = "ex_clearances"
    __table_args__ = (UniqueConstraint("exit_id", "department", name="uq_ex_clearances_exit_department"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    exit_id: Mapped[int] = mapped_column(ForeignKey("ex_cases.id", ondelete="CASCADE"), index=True)
    department: Mapped[str] = mapped_column(String(10))  # it | finance | admin | manager
    items: Mapped[list] = mapped_column(JSON, default=list)  # [{text, done}]
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | in_progress | cleared
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    recovery_amount: Mapped[float] = mapped_column(Float, default=0)  # goes into the settlement as a recovery
    remarks: Mapped[str] = mapped_column(Text, default="")
    cleared_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    exit: Mapped[ExitCase] = relationship(back_populates="clearances")
    assignee = relationship("User", foreign_keys=[assignee_id], lazy="joined")
    cleared_by = relationship("User", foreign_keys=[cleared_by_id], lazy="joined")


class KTItem(TimestampMixin, Base):
    __tablename__ = "ex_kt_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    exit_id: Mapped[int] = mapped_column(ForeignKey("ex_cases.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id", ondelete="SET NULL"))
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | in_progress | done

    recipient = relationship("Employee", lazy="joined")
    documents: Mapped[list[KTDocument]] = relationship(cascade="all, delete-orphan", order_by="KTDocument.id", lazy="selectin")


class KTDocument(TimestampMixin, Base):
    __tablename__ = "ex_kt_documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("ex_kt_items.id", ondelete="CASCADE"), index=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    stored_filename: Mapped[str] = mapped_column(String(80), unique=True)
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    uploaded_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ExitInterview(TimestampMixin, Base):
    """Answers are visible to HR and Admin only. Tenure and organisation are snapshotted for the attrition model."""

    __tablename__ = "ex_interviews"
    __audit_sensitive__ = ("primary_reason", "reasons", "ratings", "would_recommend", "would_rejoin", "liked", "improve", "comments")

    id: Mapped[int] = mapped_column(primary_key=True)
    exit_id: Mapped[int] = mapped_column(ForeignKey("ex_cases.id", ondelete="CASCADE"), unique=True)
    primary_reason: Mapped[str] = mapped_column(String(30), index=True)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    ratings: Mapped[dict] = mapped_column(JSON, default=dict)  # {manager: 1-5, pay: ..., ...}
    would_recommend: Mapped[bool | None] = mapped_column(Boolean)
    would_rejoin: Mapped[bool | None] = mapped_column(Boolean)
    liked: Mapped[str] = mapped_column(Text, default="")
    improve: Mapped[str] = mapped_column(Text, default="")
    comments: Mapped[str] = mapped_column(Text, default="")
    conducted_on: Mapped[date] = mapped_column(Date)
    submitted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Snapshot (Phase 7 attrition model)
    exit_kind: Mapped[str] = mapped_column(String(20))
    tenure_months: Mapped[int] = mapped_column(Integer)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id", ondelete="SET NULL"))
    designation_id: Mapped[int | None] = mapped_column(ForeignKey("designations.id", ondelete="SET NULL"))
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"))
    manager_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id", ondelete="SET NULL"))

    exit: Mapped[ExitCase] = relationship(back_populates="interview")


class FnfSettlement(TimestampMixin, Base):
    __tablename__ = "ex_settlements"

    id: Mapped[int] = mapped_column(primary_key=True)
    exit_id: Mapped[int] = mapped_column(ForeignKey("ex_cases.id", ondelete="CASCADE"), unique=True)
    status: Mapped[str] = mapped_column(String(10), default=FnfStatus.DRAFT, index=True)
    amounts: Mapped[dict | None] = mapped_column(EncryptedJSON)  # everything about pay, in one encrypted value:
    earnings = encrypted_part("amounts", "earnings", list)    # [{code, label, amount, note}]
    deductions = encrypted_part("amounts", "deductions", list)
    manual = encrypted_part("amounts", "manual", list)        # HR lines [{kind: earning|deduction, label, amount}]
    calculation = encrypted_part("amounts", "calculation", dict)  # inputs: months, leave, gratuity, notice, policy
    total_earnings = encrypted_part("amounts", "total_earnings", 0.0)
    total_deductions = encrypted_part("amounts", "total_deductions", 0.0)
    net = encrypted_part("amounts", "net", 0.0)  # negative = recoverable from the employee
    claim_ids: Mapped[list] = mapped_column(JSON, default=list)
    computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approval_request_id: Mapped[int | None] = mapped_column(ForeignKey("approval_requests.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_on: Mapped[date | None] = mapped_column(Date)
    payment_reference: Mapped[str | None] = mapped_column(String(80))

    exit: Mapped[ExitCase] = relationship(back_populates="settlement")


class ExitLetterTemplate(TimestampMixin, Base):
    __tablename__ = "ex_letter_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(12), unique=True)  # relieving | experience
    body: Mapped[str] = mapped_column(Text)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ExitLetter(TimestampMixin, Base):
    __tablename__ = "ex_letters"
    __table_args__ = (UniqueConstraint("exit_id", "kind", name="uq_ex_letters_exit_kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    exit_id: Mapped[int] = mapped_column(ForeignKey("ex_cases.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(12))
    body: Mapped[str] = mapped_column(Text)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("employee_documents.id", ondelete="SET NULL"))
    generated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class Contractor(TimestampMixin, Base):
    __tablename__ = "ex_contractors"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True)
    service: Mapped[str] = mapped_column(String(150), default="")
    contact_name: Mapped[str] = mapped_column(String(120), default="")
    contact_email: Mapped[str] = mapped_column(String(255), default="")
    contact_phone: Mapped[str] = mapped_column(String(20), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    documents: Mapped[list[ContractorDocument]] = relationship(back_populates="contractor", cascade="all, delete-orphan",
                                                               order_by="ContractorDocument.expiry_date", lazy="selectin")


class ContractorDocument(TimestampMixin, Base):
    __tablename__ = "ex_contractor_documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("ex_contractors.id", ondelete="CASCADE"), index=True)
    doc_type: Mapped[str] = mapped_column(String(40))
    reference: Mapped[str] = mapped_column(String(80), default="")
    issue_date: Mapped[date | None] = mapped_column(Date)
    expiry_date: Mapped[date | None] = mapped_column(Date, index=True)  # blank = does not expire
    original_filename: Mapped[str | None] = mapped_column(String(255))
    stored_filename: Mapped[str | None] = mapped_column(String(80), unique=True)
    content_type: Mapped[str | None] = mapped_column(String(100))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    notified_for: Mapped[date | None] = mapped_column(Date)  # the expiry date HR was already warned about
    uploaded_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    contractor: Mapped[Contractor] = relationship(back_populates="documents")


class LabourLawUpdate(TimestampMixin, Base):
    __tablename__ = "ex_labour_laws"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(30))
    jurisdiction: Mapped[str] = mapped_column(String(60), default="Central")
    summary: Mapped[str] = mapped_column(Text, default="")
    old_rate: Mapped[str] = mapped_column(String(100), default="")
    new_rate: Mapped[str] = mapped_column(String(100), default="")
    effective_from: Mapped[date] = mapped_column(Date, index=True)
    reference_url: Mapped[str] = mapped_column(String(300), default="")
    action: Mapped[str] = mapped_column(Text, default="")  # what HR must do
    action_done: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
