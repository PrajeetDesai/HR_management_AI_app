"""
Recruitment module tables.

Job ──< Application >── Candidate        (one application per candidate per job)
 │          │  └──< ApplicationStageHistory   (every pipeline move)
 │          ├──< Interview ──< InterviewPanelist, InterviewFeedback
 │          └──< Offer ──> CandidateDocument (offer letter PDF)
 └──< JobPanelMember                      (panel coordination)
Vendor ──< VendorContact, VendorNote;  Candidate.vendor_id (submitted by vendor)
SkillDictionary  - the editable skills list used by resume parsing.
OfferTemplate    - editable offer letter template.
CommunicationLog - every email sent to a candidate.

All tables are audited automatically (see services/audit.py).
"""
from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import JSON, BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.encryption import EncryptedInt, EncryptedString
from app.db.base import Base, TimestampMixin, utcnow


class JobStatus(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    OPEN = "open"
    ON_HOLD = "on_hold"
    CLOSED = "closed"
    REJECTED = "rejected"  # requisition rejected in the approval workflow


class Stage(StrEnum):
    APPLIED = "applied"
    SCREENED = "screened"
    INTERVIEW = "interview"
    OFFER = "offer"
    JOINED = "joined"
    REJECTED = "rejected"


PIPELINE_STAGES = [Stage.APPLIED, Stage.SCREENED, Stage.INTERVIEW, Stage.OFFER, Stage.JOINED, Stage.REJECTED]


class OfferStatus(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"  # rejected by approvers
    SENT = "sent"
    ACCEPTED = "accepted"
    DECLINED = "declined"  # declined by the candidate
    WITHDRAWN = "withdrawn"


class InterviewStatus(StrEnum):
    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------
class Job(TimestampMixin, Base):
    __tablename__ = "rec_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # JOB-0001
    title: Mapped[str] = mapped_column(String(150))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id", ondelete="SET NULL"))
    location: Mapped[str | None] = mapped_column(String(120))
    remote_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    employment_type: Mapped[str] = mapped_column(String(20), default="full_time")
    openings: Mapped[int] = mapped_column(Integer, default=1)
    experience_min: Mapped[float] = mapped_column(Float, default=0)
    experience_max: Mapped[float | None] = mapped_column(Float)
    salary_min: Mapped[int | None] = mapped_column(BigInteger)  # annual CTC budget, INR
    salary_max: Mapped[int | None] = mapped_column(BigInteger)
    skills_required: Mapped[list] = mapped_column(JSON, default=list)  # must-have
    skills_preferred: Mapped[list] = mapped_column(JSON, default=list)  # nice-to-have
    description: Mapped[str] = mapped_column(Text, default="")  # the job description (JD)
    status: Mapped[str] = mapped_column(String(20), default=JobStatus.DRAFT, index=True)
    hiring_manager_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approval_request_id: Mapped[int | None] = mapped_column(ForeignKey("approval_requests.id", ondelete="SET NULL"))

    department = relationship("Department", lazy="joined")
    hiring_manager = relationship("User", foreign_keys=[hiring_manager_id], lazy="joined")
    panel: Mapped[list[JobPanelMember]] = relationship(back_populates="job", cascade="all, delete-orphan", lazy="selectin")


class JobPanelMember(TimestampMixin, Base):
    """Panel coordination: who interviews for a job, and when they're free."""

    __tablename__ = "rec_job_panel"
    __table_args__ = (UniqueConstraint("job_id", "user_id", name="uq_rec_job_panel_job_user"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("rec_jobs.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    panel_role: Mapped[str] = mapped_column(String(60), default="Interviewer")  # e.g. Technical, HR, Hiring manager
    availability_notes: Mapped[str] = mapped_column(Text, default="")

    job: Mapped[Job] = relationship(back_populates="panel")
    user = relationship("User", lazy="joined")


# ---------------------------------------------------------------------------
# Vendors
# ---------------------------------------------------------------------------
class Vendor(TimestampMixin, Base):
    __tablename__ = "rec_vendors"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True)
    website: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(30))
    fee_percent: Mapped[float | None] = mapped_column(Float)  # placement fee, % of CTC
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str] = mapped_column(Text, default="")  # agreement terms, specialisation

    contacts: Mapped[list[VendorContact]] = relationship(back_populates="vendor", cascade="all, delete-orphan", lazy="selectin")
    note_log: Mapped[list[VendorNote]] = relationship(back_populates="vendor", cascade="all, delete-orphan",
                                                      order_by="VendorNote.created_at.desc()", lazy="selectin")


class VendorContact(TimestampMixin, Base):
    __tablename__ = "rec_vendor_contacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    vendor_id: Mapped[int] = mapped_column(ForeignKey("rec_vendors.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(30))
    title: Mapped[str | None] = mapped_column(String(100))

    vendor: Mapped[Vendor] = relationship(back_populates="contacts")


class VendorNote(Base):
    __tablename__ = "rec_vendor_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    vendor_id: Mapped[int] = mapped_column(ForeignKey("rec_vendors.id", ondelete="CASCADE"), index=True)
    body: Mapped[str] = mapped_column(Text)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    vendor: Mapped[Vendor] = relationship(back_populates="note_log")
    author = relationship("User", lazy="joined")


# ---------------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------------
class Candidate(TimestampMixin, Base):
    __tablename__ = "rec_candidates"

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(150))
    email: Mapped[str | None] = mapped_column(String(255), index=True)  # lower-cased; used for de-duplication
    phone: Mapped[str | None] = mapped_column(String(20), index=True)  # digits only (last 10); de-duplication
    location: Mapped[str | None] = mapped_column(String(120))
    current_title: Mapped[str | None] = mapped_column(String(150))
    current_company: Mapped[str | None] = mapped_column(String(150))
    total_experience: Mapped[float | None] = mapped_column(Float)  # years
    skills: Mapped[list] = mapped_column(JSON, default=list)
    education: Mapped[list] = mapped_column(JSON, default=list)
    expected_salary: Mapped[int | None] = mapped_column(EncryptedInt)  # annual INR
    current_salary: Mapped[int | None] = mapped_column(EncryptedInt)
    notice_period_days: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(30), default="manual")  # manual|resume_upload|job_portal|vendor|referral
    source_detail: Mapped[str | None] = mapped_column(String(120))  # e.g. Naukri, LinkedIn
    vendor_id: Mapped[int | None] = mapped_column(ForeignKey("rec_vendors.id", ondelete="SET NULL"), index=True)
    resume_text: Mapped[str] = mapped_column(Text, default="")  # extracted text, used for scoring
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # DPDP: candidate consent to process data
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    vendor = relationship("Vendor", lazy="joined")


class CandidateDocument(TimestampMixin, Base):
    __tablename__ = "rec_candidate_documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("rec_candidates.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(30), default="resume")  # resume|offer_letter|other
    original_filename: Mapped[str] = mapped_column(String(255))
    stored_filename: Mapped[str] = mapped_column(String(80), unique=True)
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class SkillDictionary(TimestampMixin, Base):
    """Editable skills list. `aliases` are other spellings found in resumes."""

    __tablename__ = "rec_skills"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    category: Mapped[str] = mapped_column(String(40), default="general")


# ---------------------------------------------------------------------------
# Applications & pipeline
# ---------------------------------------------------------------------------
class Application(TimestampMixin, Base):
    __tablename__ = "rec_applications"
    __table_args__ = (UniqueConstraint("job_id", "candidate_id", name="uq_rec_applications_job_candidate"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("rec_jobs.id", ondelete="CASCADE"), index=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("rec_candidates.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(20), default=Stage.APPLIED, index=True)
    shortlisted: Mapped[bool] = mapped_column(Boolean, default=False)
    score: Mapped[float | None] = mapped_column(Float)  # 0-100 screening match
    score_details: Mapped[dict | None] = mapped_column(JSON)  # breakdown + human-readable reasons
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    stage_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    job: Mapped[Job] = relationship(lazy="joined")
    candidate: Mapped[Candidate] = relationship(lazy="joined")
    history: Mapped[list[ApplicationStageHistory]] = relationship(
        back_populates="application", cascade="all, delete-orphan", order_by="ApplicationStageHistory.changed_at", lazy="selectin")


class ApplicationStageHistory(Base):
    __tablename__ = "rec_stage_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("rec_applications.id", ondelete="CASCADE"), index=True)
    from_stage: Mapped[str | None] = mapped_column(String(20))
    to_stage: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    changed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    application: Mapped[Application] = relationship(back_populates="history")
    changed_by = relationship("User", lazy="joined")


# ---------------------------------------------------------------------------
# Interviews & feedback
# ---------------------------------------------------------------------------
class Interview(TimestampMixin, Base):
    __tablename__ = "rec_interviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("rec_applications.id", ondelete="CASCADE"), index=True)
    round_name: Mapped[str] = mapped_column(String(80), default="Interview")
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)  # UTC
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    mode: Mapped[str] = mapped_column(String(20), default="video")  # video|in_person|phone
    location: Mapped[str | None] = mapped_column(String(300))  # room or meeting link
    status: Mapped[str] = mapped_column(String(15), default=InterviewStatus.SCHEDULED, index=True)
    ics_uid: Mapped[str] = mapped_column(String(120), unique=True)
    ics_sequence: Mapped[int] = mapped_column(Integer, default=0)  # bumped on reschedule/cancel
    organizer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    notes: Mapped[str | None] = mapped_column(Text)

    application: Mapped[Application] = relationship(lazy="joined")
    panelists: Mapped[list[InterviewPanelist]] = relationship(back_populates="interview", cascade="all, delete-orphan", lazy="selectin")
    feedback: Mapped[list[InterviewFeedback]] = relationship(back_populates="interview", cascade="all, delete-orphan", lazy="selectin")


class InterviewPanelist(Base):
    __tablename__ = "rec_interview_panelists"
    __table_args__ = (UniqueConstraint("interview_id", "user_id", name="uq_rec_interview_panelists_interview_user"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    interview_id: Mapped[int] = mapped_column(ForeignKey("rec_interviews.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    interview: Mapped[Interview] = relationship(back_populates="panelists")
    user = relationship("User", lazy="joined")


class InterviewFeedback(TimestampMixin, Base):
    __tablename__ = "rec_interview_feedback"
    __table_args__ = (UniqueConstraint("interview_id", "reviewer_id", name="uq_rec_interview_feedback_interview_reviewer"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    interview_id: Mapped[int] = mapped_column(ForeignKey("rec_interviews.id", ondelete="CASCADE"), index=True)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    ratings: Mapped[dict] = mapped_column(JSON, default=dict)  # {"technical": 4, "communication": 5, ...}
    overall: Mapped[float] = mapped_column(Float)
    recommendation: Mapped[str] = mapped_column(String(20))  # strong_yes|yes|no|strong_no
    comments: Mapped[str] = mapped_column(Text, default="")

    interview: Mapped[Interview] = relationship(back_populates="feedback")
    reviewer = relationship("User", lazy="joined")


# ---------------------------------------------------------------------------
# Offers & communication
# ---------------------------------------------------------------------------
class OfferTemplate(TimestampMixin, Base):
    __tablename__ = "rec_offer_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    body: Mapped[str] = mapped_column(Text)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)


class Offer(TimestampMixin, Base):
    __tablename__ = "rec_offers"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("rec_applications.id", ondelete="CASCADE"), index=True)
    designation: Mapped[str] = mapped_column(String(150))
    annual_ctc: Mapped[int | None] = mapped_column(EncryptedInt)
    joining_date: Mapped[date] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)
    body: Mapped[str | None] = mapped_column(EncryptedString)  # letter text with {placeholders}; may show the salary break-up
    status: Mapped[str] = mapped_column(String(20), default=OfferStatus.DRAFT, index=True)
    approval_request_id: Mapped[int | None] = mapped_column(ForeignKey("approval_requests.id", ondelete="SET NULL"))
    document_id: Mapped[int | None] = mapped_column(ForeignKey("rec_candidate_documents.id", ondelete="SET NULL"))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    application: Mapped[Application] = relationship(lazy="joined")
    document = relationship("CandidateDocument", lazy="joined")


class CommunicationLog(Base):
    __tablename__ = "rec_communications"

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("rec_candidates.id", ondelete="CASCADE"), index=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("rec_applications.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(30))  # status_update|reminder|rejection|interview_invite|offer|custom
    subject: Mapped[str] = mapped_column(String(250))
    body: Mapped[str] = mapped_column(Text)
    ai_drafted: Mapped[bool] = mapped_column(Boolean, default=False)
    sent_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    sent_by = relationship("User", lazy="joined")
