"""
Analytics tables (module `analytics`).

AnalyticsModel      one row per trained model version: date, rows used, accuracy, file (joblib) and checksum
AttritionScore      latest attrition risk per employee with its reasons - readable by HR and Admin only
AnalyticsAlert      alerts already sent (one per kind, key and month), so nobody is notified twice
RoleChange          history of designation changes (promotions), written when HR changes a designation

Everything else in Analytics is calculated from the other modules' tables.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, BigInteger, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utcnow


class AnalyticsModel(TimestampMixin, Base):
    __tablename__ = "an_models"
    __table_args__ = (UniqueConstraint("kind", "version", name="uq_an_models_kind_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)  # attrition | forecast | anomaly
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="active", index=True)  # active | archived
    trigger: Mapped[str] = mapped_column(String(10), default="manual")  # manual | auto
    trained_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    trained_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))  # None = automatic
    data_from: Mapped[date | None] = mapped_column(Date)
    data_to: Mapped[date | None] = mapped_column(Date)
    rows_used: Mapped[int] = mapped_column(Integer)
    accuracy: Mapped[float | None] = mapped_column(Float)  # 0-1, what it measures is in `metric`
    metric: Mapped[str] = mapped_column(String(60), default="")
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    features: Mapped[list] = mapped_column(JSON, default=list)
    filename: Mapped[str | None] = mapped_column(String(120))  # in storage/models; None once an old file is removed
    sha256: Mapped[str | None] = mapped_column(String(64))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    seconds: Mapped[float | None] = mapped_column(Float)

    trained_by = relationship("User", lazy="joined")


class AttritionScore(Base):
    """One row per active employee. Not audited: a derived value, and the audit log must not keep copies of it."""

    __tablename__ = "an_attrition_scores"
    __audit_enabled__ = False

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), unique=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("an_models.id", ondelete="CASCADE"), index=True)
    score: Mapped[float] = mapped_column(Float)  # probability (0-1) of resigning within the horizon
    previous_score: Mapped[float | None] = mapped_column(Float)  # before the latest change of date
    reasons: Mapped[list] = mapped_column(JSON, default=list)  # strongest factors that raise the risk
    factors: Mapped[list] = mapped_column(JSON, default=list)  # every factor with its contribution
    scored_on: Mapped[date] = mapped_column(Date, index=True)

    employee = relationship("Employee", lazy="joined")


class AnalyticsAlert(Base):
    __tablename__ = "an_alerts"
    __audit_enabled__ = False
    __table_args__ = (UniqueConstraint("kind", "key", "period", name="uq_an_alerts_kind_key_period"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))
    key: Mapped[str] = mapped_column(String(60))
    period: Mapped[str] = mapped_column(String(7))  # YYYY-MM
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RoleChange(TimestampMixin, Base):
    __tablename__ = "wf_role_changes"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    from_designation_id: Mapped[int | None] = mapped_column(ForeignKey("designations.id", ondelete="SET NULL"))
    to_designation_id: Mapped[int | None] = mapped_column(ForeignKey("designations.id", ondelete="SET NULL"))
    effective_date: Mapped[date] = mapped_column(Date, index=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
