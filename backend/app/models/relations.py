"""
Employee Relations tables (module `employee_relations`) and Strategic records.

Survey ──< SurveyQuestion, SurveyResponse     engagement surveys; anonymous responses keep no identity (6.1)
Grievance ──< GrievanceNote; GrievanceExample  grievances with AI category/priority; HR overrides retrain (6.3)
Feedback                                        performance feedback (6.2)
EngagementEvent ──< EventParticipant            engagement events (6.4)
KpiDefinition                                   KPIs per role / designation (6.11)
AppraisalCycle ──< Appraisal                    cycles, self + manager review, weighted rating (6.5, 6.6)
IncrementProposal                               increments via the increment_approval workflow (6.7)
ERCase ──< CaseNote                             issues, conflicts, retention efforts (6.8 - 6.10)
StrategicItem ──< StrategicNote                 stakeholders, plans, decisions, retention strategy, conflict mgmt (8.x)
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.encryption import EncryptedInt
from app.db.base import Base, TimestampMixin, utcnow


# ---- Surveys ------------------------------------------------------------------------
class Survey(TimestampMixin, Base):
    __tablename__ = "er_surveys"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(150))
    description: Mapped[str] = mapped_column(Text, default="")
    anonymous: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(10), default="draft", index=True)  # draft | open | closed
    closes_on: Mapped[date | None] = mapped_column(Date)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    questions: Mapped[list[SurveyQuestion]] = relationship(back_populates="survey", cascade="all, delete-orphan",
                                                           order_by="SurveyQuestion.position", lazy="selectin")


class SurveyQuestion(Base):
    __tablename__ = "er_survey_questions"

    id: Mapped[int] = mapped_column(primary_key=True)
    survey_id: Mapped[int] = mapped_column(ForeignKey("er_surveys.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(10))  # rating (1-5) | choice | text
    options: Mapped[list] = mapped_column(JSON, default=list)
    required: Mapped[bool] = mapped_column(Boolean, default=True)

    survey: Mapped[Survey] = relationship(back_populates="questions")


class SurveyResponse(Base):
    __tablename__ = "er_survey_responses"
    __audit_sensitive__ = ("respondent_key",)
    __table_args__ = (UniqueConstraint("survey_id", "respondent_key", name="uq_er_survey_responses_survey_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    survey_id: Mapped[int] = mapped_column(ForeignKey("er_surveys.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id", ondelete="SET NULL"))  # None when anonymous
    respondent_key: Mapped[str] = mapped_column(String(64))  # HMAC(user, survey): stops double answers, can't be reversed
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id", ondelete="SET NULL"))  # for breakdowns
    answers: Mapped[dict] = mapped_column(JSON)  # {question_id: value}
    sentiment: Mapped[dict] = mapped_column(JSON, default=dict)  # {question_id: compound}
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---- Grievances ------------------------------------------------------------------------
class Grievance(TimestampMixin, Base):
    __tablename__ = "er_grievances"
    __audit_sensitive__ = ("reporter_key",)  # would link an anonymous report to the same person's named ones

    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(20), unique=True)  # GRV-0001
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id", ondelete="SET NULL"))  # None when anonymous
    reporter_key: Mapped[str] = mapped_column(String(64), index=True)  # lets the reporter follow an anonymous case
    anonymous: Mapped[bool] = mapped_column(Boolean, default=False)
    subject: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(30), index=True)
    priority: Mapped[str] = mapped_column(String(10), index=True)  # high | medium | low
    classified_by: Mapped[str] = mapped_column(String(10))  # model | rules | hr
    confidence: Mapped[float | None] = mapped_column(Float)
    suggestion: Mapped[dict] = mapped_column(JSON, default=dict)  # what the classifier proposed
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)  # open | in_progress | resolved | closed
    assigned_to_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    resolution: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    employee = relationship("Employee", lazy="joined")
    assigned_to = relationship("User", lazy="joined")
    notes: Mapped[list[GrievanceNote]] = relationship(back_populates="grievance", cascade="all, delete-orphan",
                                                      order_by="GrievanceNote.created_at", lazy="selectin")


class GrievanceNote(Base):
    __tablename__ = "er_grievance_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    grievance_id: Mapped[int] = mapped_column(ForeignKey("er_grievances.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    body: Mapped[str] = mapped_column(Text)
    internal: Mapped[bool] = mapped_column(Boolean, default=False)  # HR-only note; others are visible to the reporter
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    grievance: Mapped[Grievance] = relationship(back_populates="notes")
    author = relationship("User", lazy="joined")


class GrievanceExample(TimestampMixin, Base):
    """Labelled training text for the classifier (seeded examples + HR corrections)."""

    __tablename__ = "er_grievance_examples"

    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(30))
    priority: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(10), default="seed")  # seed | hr


# ---- Feedback & events ----------------------------------------------------------------------
class Feedback(TimestampMixin, Base):
    __tablename__ = "er_feedback"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)  # about whom
    giver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(12))  # praise | improvement | general
    text: Mapped[str] = mapped_column(Text)
    shared: Mapped[bool] = mapped_column(Boolean, default=True)  # visible to the employee

    employee = relationship("Employee", lazy="joined")
    giver = relationship("User", lazy="joined")


class EngagementEvent(TimestampMixin, Base):
    __tablename__ = "er_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(150))
    description: Mapped[str] = mapped_column(Text, default="")
    event_date: Mapped[date] = mapped_column(Date, index=True)
    location: Mapped[str | None] = mapped_column(String(200))
    budget: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(12), default="planned")  # planned | done | cancelled
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    participants: Mapped[list[EventParticipant]] = relationship(back_populates="event", cascade="all, delete-orphan", lazy="selectin")


class EventParticipant(Base):
    __tablename__ = "er_event_participants"
    __table_args__ = (UniqueConstraint("event_id", "employee_id", name="uq_er_event_participants_event_employee"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("er_events.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"))
    rsvp: Mapped[str] = mapped_column(String(10), default="yes")  # yes | no | maybe

    event: Mapped[EngagementEvent] = relationship(back_populates="participants")
    employee = relationship("Employee", lazy="joined")


# ---- Appraisals -----------------------------------------------------------------------------
class KpiDefinition(TimestampMixin, Base):
    __tablename__ = "er_kpis"

    id: Mapped[int] = mapped_column(primary_key=True)
    designation_id: Mapped[int] = mapped_column(ForeignKey("designations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(150))
    description: Mapped[str] = mapped_column(Text, default="")
    target: Mapped[str] = mapped_column(String(150), default="")
    weight: Mapped[float] = mapped_column(Float, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    designation = relationship("Designation", lazy="joined")


class AppraisalCycle(TimestampMixin, Base):
    __tablename__ = "er_appraisal_cycles"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), default="draft", index=True)  # draft | active | closed
    # {"kpi": 70, "competency": 30, "self_share": 0}, bands [{"min": 4.5, "label": "Outstanding", "increment": 12}, ...]
    weights: Mapped[dict] = mapped_column(JSON, default=dict)
    bands: Mapped[list] = mapped_column(JSON, default=list)
    competencies: Mapped[list] = mapped_column(JSON, default=list)  # names rated by the manager
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    appraisals: Mapped[list[Appraisal]] = relationship(back_populates="cycle", cascade="all, delete-orphan")


class Appraisal(TimestampMixin, Base):
    __tablename__ = "er_appraisals"
    __table_args__ = (UniqueConstraint("cycle_id", "employee_id", name="uq_er_appraisals_cycle_employee"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cycle_id: Mapped[int] = mapped_column(ForeignKey("er_appraisal_cycles.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    reviewer_employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id", ondelete="SET NULL"))  # manager at launch
    kpis: Mapped[list] = mapped_column(JSON, default=list)  # snapshot [{id, name, target, weight}]
    status: Mapped[str] = mapped_column(String(15), default="self_review", index=True)  # self_review | manager_review | completed
    self_scores: Mapped[dict] = mapped_column(JSON, default=dict)  # {kpi_id: 1-5}
    self_comments: Mapped[str] = mapped_column(Text, default="")
    manager_scores: Mapped[dict] = mapped_column(JSON, default=dict)
    competency_scores: Mapped[dict] = mapped_column(JSON, default=dict)  # {competency: 1-5}
    manager_comments: Mapped[str] = mapped_column(Text, default="")
    score: Mapped[float | None] = mapped_column(Float)
    rating: Mapped[str | None] = mapped_column(String(40))
    breakdown: Mapped[dict] = mapped_column(JSON, default=dict)
    self_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    manager_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    cycle: Mapped[AppraisalCycle] = relationship(back_populates="appraisals")
    employee = relationship("Employee", foreign_keys=[employee_id], lazy="joined")
    reviewer = relationship("Employee", foreign_keys=[reviewer_employee_id], lazy="joined")


class IncrementProposal(TimestampMixin, Base):
    __tablename__ = "er_increments"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    appraisal_id: Mapped[int | None] = mapped_column(ForeignKey("er_appraisals.id", ondelete="SET NULL"))
    current_ctc: Mapped[int | None] = mapped_column(EncryptedInt)
    percent: Mapped[float] = mapped_column(Float)
    proposed_ctc: Mapped[int | None] = mapped_column(EncryptedInt)
    effective_date: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)  # pending | approved | rejected | cancelled
    approval_request_id: Mapped[int | None] = mapped_column(ForeignKey("approval_requests.id", ondelete="SET NULL"))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    employee = relationship("Employee", lazy="joined")


# ---- Cases (issues, conflicts, retention) and strategic records ---------------------------------
class ERCase(TimestampMixin, Base):
    __tablename__ = "er_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(12), index=True)  # issue | conflict | retention
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    employee_ids: Mapped[list] = mapped_column(JSON, default=list)  # people involved
    priority: Mapped[str] = mapped_column(String(10), default="medium")
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)  # open | in_progress | resolved | closed
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    due_date: Mapped[date | None] = mapped_column(Date)
    outcome: Mapped[str] = mapped_column(Text, default="")

    owner = relationship("User", lazy="joined")
    notes: Mapped[list[CaseNote]] = relationship(back_populates="case", cascade="all, delete-orphan",
                                                 order_by="CaseNote.created_at", lazy="selectin")


class CaseNote(Base):
    __tablename__ = "er_case_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("er_cases.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    case: Mapped[ERCase] = relationship(back_populates="notes")
    author = relationship("User", lazy="joined")


class StrategicItem(TimestampMixin, Base):
    __tablename__ = "st_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)  # stakeholder | plan | decision | retention_strategy | conflict
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(15), default="open", index=True)
    due_date: Mapped[date | None] = mapped_column(Date)
    details: Mapped[dict] = mapped_column(JSON, default=dict)  # kind-specific: organisation, decision, rationale ...

    owner = relationship("User", lazy="joined")
    notes: Mapped[list[StrategicNote]] = relationship(back_populates="item", cascade="all, delete-orphan",
                                                      order_by="StrategicNote.created_at", lazy="selectin")


class StrategicNote(Base):
    __tablename__ = "st_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("st_items.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    item: Mapped[StrategicItem] = relationship(back_populates="notes")
    author = relationship("User", lazy="joined")
