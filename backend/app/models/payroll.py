"""
Attendance, leave, payroll, claims and statutory compliance tables.

Shift ──< ShiftAssignment >── Employee ──1 PayProfile (UAN, ESIC no., PT state, biometric ID)
Punch (raw device/import rows) -> AttendanceDay (one per employee per day, with flags)
OvertimeEntry (manager approves)        LeaveType ──< LeaveBalance, LeaveRequest ;  Holiday
Claim (reimbursement | travel)          StatutorySetting (pf | esic | pt | payroll | claims, effective dates)
PayrollRun ──< Payslip ;  PayrollRun ──< ComplianceFile, Challan

Times from devices are local wall-clock times (no time zone), stored as naive DateTime/Time.
All tables are audited automatically (see services/audit.py).
"""
from __future__ import annotations

from datetime import date, datetime, time
from enum import StrEnum

from sqlalchemy import JSON, BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, Time, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.encryption import EncryptedJSON, EncryptedString, encrypted_part
from app.db.base import Base, TimestampMixin


class DayStatus(StrEnum):
    PRESENT = "present"
    HALF_DAY = "half_day"
    ABSENT = "absent"
    LEAVE = "leave"
    HOLIDAY = "holiday"
    WEEKLY_OFF = "weekly_off"


class RequestStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    PAID = "paid"  # claims only: included in a locked payroll run


class RunStatus(StrEnum):
    DRAFT = "draft"
    REVIEWED = "reviewed"
    LOCKED = "locked"


# ---- Roster -------------------------------------------------------------------------
class Shift(TimestampMixin, Base):
    __tablename__ = "pay_shifts"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    start_time: Mapped[time] = mapped_column(Time)
    end_time: Mapped[time] = mapped_column(Time)  # may be earlier than start (night shift)
    grace_minutes: Mapped[int] = mapped_column(Integer, default=10)
    half_day_minutes: Mapped[int] = mapped_column(Integer, default=240)  # worked less than this = half day
    weekly_offs: Mapped[list] = mapped_column(JSON, default=lambda: [6])  # Python weekday numbers, 6 = Sunday
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)


class ShiftAssignment(TimestampMixin, Base):
    __tablename__ = "pay_shift_assignments"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    shift_id: Mapped[int] = mapped_column(ForeignKey("pay_shifts.id", ondelete="CASCADE"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)

    shift: Mapped[Shift] = relationship(lazy="joined")
    employee = relationship("Employee", lazy="joined")


class PayProfile(TimestampMixin, Base):
    """Payroll/statutory identifiers per employee."""

    __tablename__ = "pay_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), unique=True)
    uan: Mapped[str | None] = mapped_column(EncryptedString)
    esic_number: Mapped[str | None] = mapped_column(EncryptedString)
    pt_state: Mapped[str | None] = mapped_column(String(40))  # blank = site's state, else the default state
    pf_applicable: Mapped[bool] = mapped_column(Boolean, default=True)
    biometric_id: Mapped[str | None] = mapped_column(String(30), unique=True)  # user ID on the attendance device

    employee = relationship("Employee", lazy="joined")


# ---- Attendance ---------------------------------------------------------------------
class Punch(Base):
    __tablename__ = "pay_punches"
    __audit_enabled__ = False  # raw machine data, high volume
    __table_args__ = (UniqueConstraint("employee_id", "punched_at", name="uq_pay_punches_employee_time"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    punched_at: Mapped[datetime] = mapped_column(DateTime, index=True)  # local wall-clock time
    source: Mapped[str] = mapped_column(String(20), default="import")  # import | device | manual


class AttendanceDay(TimestampMixin, Base):
    __tablename__ = "pay_attendance"
    __audit_enabled__ = False  # rebuilt from punches, high volume; corrections by HR are audited explicitly
    __table_args__ = (UniqueConstraint("employee_id", "day", name="uq_pay_attendance_employee_day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    shift_id: Mapped[int | None] = mapped_column(ForeignKey("pay_shifts.id", ondelete="SET NULL"))
    first_in: Mapped[time | None] = mapped_column(Time)
    last_out: Mapped[time | None] = mapped_column(Time)
    worked_minutes: Mapped[int] = mapped_column(Integer, default=0)
    late_minutes: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(12), index=True)
    flags: Mapped[list] = mapped_column(JSON, default=list)  # late | missing_punch | absent | early_exit
    note: Mapped[str | None] = mapped_column(String(300))  # manual correction reason

    employee = relationship("Employee", lazy="joined")


class OvertimeEntry(TimestampMixin, Base):
    __tablename__ = "pay_overtime"
    __table_args__ = (UniqueConstraint("employee_id", "day", name="uq_pay_overtime_employee_day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    minutes: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), default=RequestStatus.PENDING, index=True)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)

    employee = relationship("Employee", lazy="joined")


# ---- Leave --------------------------------------------------------------------------
class Holiday(TimestampMixin, Base):
    __tablename__ = "pay_holidays"

    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, unique=True)
    name: Mapped[str] = mapped_column(String(120))


class LeaveType(TimestampMixin, Base):
    __tablename__ = "pay_leave_types"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)  # CL, SL, EL, LOP
    name: Mapped[str] = mapped_column(String(80))
    annual_quota: Mapped[float] = mapped_column(Float, default=0)
    accrual: Mapped[str] = mapped_column(String(10), default="yearly")  # yearly (all on 1 Jan) | monthly (quota/12 each month)
    carry_forward_max: Mapped[float] = mapped_column(Float, default=0)
    paid: Mapped[bool] = mapped_column(Boolean, default=True)  # unpaid (LOP) leave reduces pay and has no balance
    allow_half_day: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class LeaveBalance(TimestampMixin, Base):
    __tablename__ = "pay_leave_balances"
    __table_args__ = (UniqueConstraint("employee_id", "leave_type_id", "year", name="uq_pay_leave_balances_emp_type_year"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    leave_type_id: Mapped[int] = mapped_column(ForeignKey("pay_leave_types.id", ondelete="CASCADE"))
    year: Mapped[int] = mapped_column(Integer)
    opening: Mapped[float] = mapped_column(Float, default=0)  # carried forward
    adjusted: Mapped[float] = mapped_column(Float, default=0)  # manual HR adjustment (+/-)
    used: Mapped[float] = mapped_column(Float, default=0)

    leave_type: Mapped[LeaveType] = relationship(lazy="joined")


class LeaveRequest(TimestampMixin, Base):
    __tablename__ = "pay_leave_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    leave_type_id: Mapped[int] = mapped_column(ForeignKey("pay_leave_types.id"))
    start_date: Mapped[date] = mapped_column(Date, index=True)
    end_date: Mapped[date] = mapped_column(Date, index=True)
    half_day: Mapped[bool] = mapped_column(Boolean, default=False)
    days: Mapped[float] = mapped_column(Float)  # working days, excluding weekly offs and holidays
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), default=RequestStatus.PENDING, index=True)
    approval_request_id: Mapped[int | None] = mapped_column(ForeignKey("approval_requests.id", ondelete="SET NULL"))
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    leave_type: Mapped[LeaveType] = relationship(lazy="joined")
    employee = relationship("Employee", lazy="joined")


# ---- Claims -------------------------------------------------------------------------
class Claim(TimestampMixin, Base):
    """Reimbursement (bill-based) or travel (TA/DA) claim."""

    __tablename__ = "pay_claims"

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(15), index=True)  # reimbursement | travel
    category: Mapped[str] = mapped_column(String(30))  # medical, internet, fuel, meals, other | travel
    description: Mapped[str] = mapped_column(Text, default="")
    bill_date: Mapped[date] = mapped_column(Date)
    amount_claimed: Mapped[float] = mapped_column(Float)
    amount_eligible: Mapped[float] = mapped_column(Float)  # after the policy check / TA-DA calculation
    amount_approved: Mapped[float | None] = mapped_column(Float)
    calculation: Mapped[dict] = mapped_column(JSON, default=dict)  # policy check / TA-DA breakdown and notes
    travel: Mapped[dict | None] = mapped_column(JSON)  # {from_date, to_date, city_tier, mode, distance_km, fare, lodging}
    # Bill (optional for travel)
    stored_filename: Mapped[str | None] = mapped_column(String(80))
    original_filename: Mapped[str | None] = mapped_column(String(255))
    content_type: Mapped[str | None] = mapped_column(String(100))
    ocr: Mapped[dict] = mapped_column(JSON, default=dict)  # {method, amount, date, note}
    status: Mapped[str] = mapped_column(String(12), default=RequestStatus.PENDING, index=True)
    approval_request_id: Mapped[int | None] = mapped_column(ForeignKey("approval_requests.id", ondelete="SET NULL"))
    payroll_run_id: Mapped[int | None] = mapped_column(ForeignKey("pay_runs.id", ondelete="SET NULL"))
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    employee = relationship("Employee", lazy="joined")


# ---- Statutory settings ----------------------------------------------------------------------
class StatutorySetting(TimestampMixin, Base):
    """A versioned rule set. The row with the latest effective_from <= the payroll month applies."""

    __tablename__ = "pay_statutory_settings"
    __table_args__ = (UniqueConstraint("kind", "effective_from", name="uq_pay_statutory_settings_kind_from"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(15), index=True)  # pf | esic | pt | payroll | claims
    effective_from: Mapped[date] = mapped_column(Date)
    config: Mapped[dict] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(Text, default="")
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


# ---- Payroll ---------------------------------------------------------------------------------
class PayrollRun(TimestampMixin, Base):
    __tablename__ = "pay_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default=RunStatus.DRAFT, index=True)
    totals: Mapped[dict] = mapped_column(JSON, default=dict)
    settings_used: Mapped[dict] = mapped_column(JSON, default=dict)  # snapshot of the rules applied
    computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payslips_emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    __table_args__ = (UniqueConstraint("year", "month", name="uq_pay_runs_year_month"),)

    payslips: Mapped[list[Payslip]] = relationship(back_populates="run", cascade="all, delete-orphan")
    files: Mapped[list[ComplianceFile]] = relationship(back_populates="run", cascade="all, delete-orphan", lazy="selectin")
    challans: Mapped[list[Challan]] = relationship(back_populates="run", cascade="all, delete-orphan", lazy="selectin")


class Payslip(TimestampMixin, Base):
    """Produced by a payroll run (the run itself is audited: compute, review, lock, unlock)."""

    __tablename__ = "pay_payslips"
    __audit_enabled__ = False  # high volume; see PayrollRun
    __table_args__ = (UniqueConstraint("run_id", "employee_id", name="uq_pay_payslips_run_employee"),
                      Index("ix_pay_payslips_run_updated", "run_id", "updated_at"))

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pay_runs.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    days_in_month: Mapped[int] = mapped_column(Integer)
    paid_days: Mapped[float] = mapped_column(Float)
    lop_days: Mapped[float] = mapped_column(Float, default=0)
    amounts: Mapped[dict | None] = mapped_column(EncryptedJSON)  # everything about pay, in one encrypted value:
    earnings = encrypted_part("amounts", "earnings", dict)  # {basic, hra, special_allowance, other_allowances, overtime, reimbursements}
    deductions = encrypted_part("amounts", "deductions", dict)  # {pf, esic, pt}
    employer = encrypted_part("amounts", "employer", dict)  # {eps, epf_diff, edli, pf_admin, esic}
    statutory = encrypted_part("amounts", "statutory", dict)  # wages used: pf_wages, eps_wages, esic_wages, pt_state, uan ...
    gross = encrypted_part("amounts", "gross", 0.0)
    net_pay = encrypted_part("amounts", "net_pay", 0.0)
    notes: Mapped[list] = mapped_column(JSON, default=list)
    stored_filename: Mapped[str | None] = mapped_column(String(80))  # PDF, generated when the run is locked
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    run: Mapped[PayrollRun] = relationship(back_populates="payslips")
    employee = relationship("Employee", lazy="joined")


class ComplianceFile(TimestampMixin, Base):
    __tablename__ = "pay_compliance_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pay_runs.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # pf_ecr | esic | pt_register | salary_register | salary_register_pdf
    original_filename: Mapped[str] = mapped_column(String(255))
    stored_filename: Mapped[str] = mapped_column(String(80), unique=True)
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))

    run: Mapped[PayrollRun] = relationship(back_populates="files")


class Challan(TimestampMixin, Base):
    __tablename__ = "pay_challans"
    __table_args__ = (UniqueConstraint("run_id", "kind", name="uq_pay_challans_run_kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pay_runs.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # pf | esic | pt
    amount: Mapped[float] = mapped_column(Float)
    due_date: Mapped[date] = mapped_column(Date)
    challan_number: Mapped[str | None] = mapped_column(String(60))
    paid_on: Mapped[date | None] = mapped_column(Date)

    run: Mapped[PayrollRun] = relationship(back_populates="challans")
