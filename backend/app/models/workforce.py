"""
Workforce Planning tables (module `workforce_planning`).

HeadcountPlan        planned headcount per department (and optionally project) per year (4.1)
EmployeeSkill        skills matrix: employee x skill (from the shared skills list) x level 1-5 (4.2)
SkillRequirement     skills a department/project needs: skill, minimum level, people needed (4.9)
EmployeeMovement     site / project transfers with history (4.5)
BillableStatus       billable / bench / non-billable periods (4.7)
Training ──< TrainingNomination   calendar, nominations, attendance, pre/post scores, feedback (4.8, 4.10)
Site tracking (4.4) is derived from employees.site_id.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class HeadcountPlan(TimestampMixin, Base):
    __tablename__ = "wf_headcount_plans"
    __table_args__ = (UniqueConstraint("year", "department_id", "project_id", name="uq_wf_headcount_plans_year_dept_project"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    year: Mapped[int] = mapped_column(Integer, index=True)
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id", ondelete="CASCADE"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    planned: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text, default="")

    department = relationship("Department", lazy="joined")
    project = relationship("Project", lazy="joined")


class EmployeeSkill(TimestampMixin, Base):
    __tablename__ = "wf_employee_skills"
    __table_args__ = (UniqueConstraint("employee_id", "skill_id", name="uq_wf_employee_skills_employee_skill"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    skill_id: Mapped[int] = mapped_column(ForeignKey("rec_skills.id", ondelete="CASCADE"), index=True)
    level: Mapped[int] = mapped_column(Integer)  # 1 Beginner ... 5 Expert
    assessed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    skill = relationship("SkillDictionary", lazy="joined")
    employee = relationship("Employee", lazy="joined")


class SkillRequirement(TimestampMixin, Base):
    __tablename__ = "wf_skill_requirements"

    id: Mapped[int] = mapped_column(primary_key=True)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id", ondelete="CASCADE"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    skill_id: Mapped[int] = mapped_column(ForeignKey("rec_skills.id", ondelete="CASCADE"))
    min_level: Mapped[int] = mapped_column(Integer, default=3)
    needed: Mapped[int] = mapped_column(Integer, default=1)  # people with at least min_level
    note: Mapped[str] = mapped_column(Text, default="")

    skill = relationship("SkillDictionary", lazy="joined")
    department = relationship("Department", lazy="joined")
    project = relationship("Project", lazy="joined")


class EmployeeMovement(TimestampMixin, Base):
    __tablename__ = "wf_movements"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    from_site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"))
    to_site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"))
    from_project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    to_project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    effective_date: Mapped[date] = mapped_column(Date, index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    employee = relationship("Employee", lazy="joined")
    from_site = relationship("Site", foreign_keys=[from_site_id], lazy="joined")
    to_site = relationship("Site", foreign_keys=[to_site_id], lazy="joined")
    from_project = relationship("Project", foreign_keys=[from_project_id], lazy="joined")
    to_project = relationship("Project", foreign_keys=[to_project_id], lazy="joined")


class BillableStatus(TimestampMixin, Base):
    __tablename__ = "wf_billability"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(15))  # billable | bench | non_billable
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)  # None = current
    note: Mapped[str] = mapped_column(Text, default="")

    employee = relationship("Employee", lazy="joined")
    project = relationship("Project", lazy="joined")


class Training(TimestampMixin, Base):
    __tablename__ = "wf_trainings"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(150))
    description: Mapped[str] = mapped_column(Text, default="")
    trainer: Mapped[str | None] = mapped_column(String(120))
    skill_id: Mapped[int | None] = mapped_column(ForeignKey("rec_skills.id", ondelete="SET NULL"))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    location: Mapped[str | None] = mapped_column(String(200))
    capacity: Mapped[int] = mapped_column(Integer, default=20)
    status: Mapped[str] = mapped_column(String(12), default="planned")  # planned | completed | cancelled
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    skill = relationship("SkillDictionary", lazy="joined")
    nominations: Mapped[list[TrainingNomination]] = relationship(back_populates="training", cascade="all, delete-orphan", lazy="selectin")


class TrainingNomination(TimestampMixin, Base):
    __tablename__ = "wf_training_nominations"
    __table_args__ = (UniqueConstraint("training_id", "employee_id", name="uq_wf_training_nominations_training_employee"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    training_id: Mapped[int] = mapped_column(ForeignKey("wf_trainings.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="nominated")  # nominated | attended | absent | withdrawn
    pre_score: Mapped[float | None] = mapped_column(Float)  # 0-100
    post_score: Mapped[float | None] = mapped_column(Float)
    feedback_rating: Mapped[int | None] = mapped_column(Integer)  # 1-5
    feedback_comment: Mapped[str] = mapped_column(Text, default="")
    nominated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    training: Mapped[Training] = relationship(back_populates="nominations")
    employee = relationship("Employee", lazy="joined")
