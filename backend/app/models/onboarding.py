"""
Onboarding module tables.

Onboarding (one per new joiner) ──< OnboardingDocument   (ID proofs, certificates + verification checks)
          │                      ├──< OnboardingTask       (technical validation + IT checklists)
          │                      └──< InductionAttendance >── InductionSession
          ├──> Application / Candidate / Offer   (when the joiner came through Recruitment)
          └──> Employee / User                   (created at the "Employee record" step)

ID numbers (Aadhaar, PAN), CTC and extracted document text are encrypted at rest.
All tables are audited automatically (see services/audit.py).
"""
from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import JSON, BigInteger, Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.encryption import EncryptedString
from app.db.base import Base, TimestampMixin


class OnboardingStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class DocType(StrEnum):
    AADHAAR = "aadhaar"
    PAN = "pan"
    EDUCATION = "education_certificate"
    EXPERIENCE = "experience_letter"
    PHOTO = "photo"
    ADDRESS = "address_proof"
    OTHER = "other"


class DocStatus(StrEnum):
    PENDING = "pending"  # uploaded, waiting for HR review
    VERIFIED = "verified"
    REJECTED = "rejected"


class TaskCategory(StrEnum):
    TECHNICAL = "technical"
    IT = "it"


class TaskStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    NOT_APPLICABLE = "not_applicable"


class TechResult(StrEnum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"


class Onboarding(TimestampMixin, Base):
    __tablename__ = "onb_joiners"
    __audit_sensitive__ = ("aadhaar_number", "pan_number", "annual_ctc")

    id: Mapped[int] = mapped_column(primary_key=True)
    # Source (Recruitment) - optional: joiners can also be added directly.
    application_id: Mapped[int | None] = mapped_column(ForeignKey("rec_applications.id", ondelete="SET NULL"), unique=True)
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("rec_candidates.id", ondelete="SET NULL"), index=True)
    offer_id: Mapped[int | None] = mapped_column(ForeignKey("rec_offers.id", ondelete="SET NULL"))

    # Data entered by HR - document checks compare against these.
    full_name: Mapped[str] = mapped_column(String(150))
    email: Mapped[str | None] = mapped_column(String(255), index=True)  # personal email
    phone: Mapped[str | None] = mapped_column(String(20))
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    gender: Mapped[str | None] = mapped_column(String(20))
    aadhaar_number: Mapped[str | None] = mapped_column(EncryptedString)
    pan_number: Mapped[str | None] = mapped_column(EncryptedString)
    designation: Mapped[str] = mapped_column(String(150))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id", ondelete="SET NULL"))
    joining_date: Mapped[date] = mapped_column(Date, index=True)
    annual_ctc: Mapped[str | None] = mapped_column(EncryptedString)  # from the accepted offer (stored as text)
    requires_experience_letter: Mapped[bool] = mapped_column(Boolean, default=True)

    # Technical validation (2.2)
    technical_lead_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    tech_result: Mapped[str] = mapped_column(String(10), default=TechResult.PENDING)
    tech_remarks: Mapped[str] = mapped_column(Text, default="")
    tech_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Project tagging (2.6)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"))
    manager_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id", ondelete="SET NULL"))

    # HRMS entry (2.3 / 2.4)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id", ondelete="SET NULL"), unique=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    status: Mapped[str] = mapped_column(String(15), default=OnboardingStatus.IN_PROGRESS, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    welcome_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    department = relationship("Department", lazy="joined")
    project = relationship("Project", lazy="joined")
    site = relationship("Site", lazy="joined")
    manager = relationship("Employee", foreign_keys=[manager_id], lazy="joined")
    employee = relationship("Employee", foreign_keys=[employee_id], lazy="joined")
    technical_lead = relationship("User", foreign_keys=[technical_lead_id], lazy="joined")
    documents: Mapped[list[OnboardingDocument]] = relationship(back_populates="onboarding", cascade="all, delete-orphan",
                                                               order_by="OnboardingDocument.created_at", lazy="selectin")
    tasks: Mapped[list[OnboardingTask]] = relationship(back_populates="onboarding", cascade="all, delete-orphan",
                                                       order_by="OnboardingTask.sort_order", lazy="selectin")
    attendance: Mapped[list[InductionAttendance]] = relationship(back_populates="onboarding", cascade="all, delete-orphan", lazy="selectin")


class OnboardingDocument(TimestampMixin, Base):
    __tablename__ = "onb_documents"
    __audit_sensitive__ = ("extracted_text",)

    id: Mapped[int] = mapped_column(primary_key=True)
    onboarding_id: Mapped[int] = mapped_column(ForeignKey("onb_joiners.id", ondelete="CASCADE"), index=True)
    doc_type: Mapped[str] = mapped_column(String(30))
    original_filename: Mapped[str] = mapped_column(String(255))
    stored_filename: Mapped[str] = mapped_column(String(80), unique=True)
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    # Verification (2.1)
    extracted_text: Mapped[str | None] = mapped_column(EncryptedString)  # may contain ID numbers
    extraction_method: Mapped[str] = mapped_column(String(20), default="none")  # pdf_text | ocr | docx | text | none
    extraction_note: Mapped[str | None] = mapped_column(String(300))
    checks: Mapped[list] = mapped_column(JSON, default=list)  # [{key, label, status: pass|warn|fail|manual, detail}] - masked values only
    status: Mapped[str] = mapped_column(String(10), default=DocStatus.PENDING, index=True)
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    uploaded_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    onboarding: Mapped[Onboarding] = relationship(back_populates="documents")
    reviewed_by = relationship("User", foreign_keys=[reviewed_by_id], lazy="joined")


class OnboardingTask(TimestampMixin, Base):
    """One checklist item: technical validation or IT coordination."""

    __tablename__ = "onb_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    onboarding_id: Mapped[int] = mapped_column(ForeignKey("onb_joiners.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(15), index=True)
    title: Mapped[str] = mapped_column(String(150))
    status: Mapped[str] = mapped_column(String(15), default=TaskStatus.PENDING)
    notes: Mapped[str] = mapped_column(Text, default="")  # e.g. laptop asset tag, email ID created
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    onboarding: Mapped[Onboarding] = relationship(back_populates="tasks")
    done_by = relationship("User", lazy="joined")


class InductionSession(TimestampMixin, Base):
    __tablename__ = "onb_induction_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(150))
    description: Mapped[str] = mapped_column(Text, default="")
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    location: Mapped[str | None] = mapped_column(String(300))  # room or meeting link
    facilitator_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    ics_uid: Mapped[str] = mapped_column(String(120), unique=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    facilitator = relationship("User", foreign_keys=[facilitator_id], lazy="joined")
    attendance: Mapped[list[InductionAttendance]] = relationship(back_populates="session", cascade="all, delete-orphan", lazy="selectin")


class InductionAttendance(Base):
    __tablename__ = "onb_induction_attendance"
    __table_args__ = (UniqueConstraint("session_id", "onboarding_id", name="uq_onb_induction_attendance_session_joiner"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("onb_induction_sessions.id", ondelete="CASCADE"), index=True)
    onboarding_id: Mapped[int] = mapped_column(ForeignKey("onb_joiners.id", ondelete="CASCADE"), index=True)
    attended: Mapped[bool | None] = mapped_column(Boolean)  # None = not marked yet
    marked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    marked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    session: Mapped[InductionSession] = relationship(back_populates="attendance", lazy="joined")
    onboarding: Mapped[Onboarding] = relationship(back_populates="attendance")
