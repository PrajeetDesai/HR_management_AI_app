"""Request/response schemas for the onboarding module."""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.schemas.common import LongText, ORMModel, Phone, SafeStr
from app.schemas.employee import EmployeeSummary, LookupOut
from app.schemas.recruitment import UserMini
from app.services.onboarding.verification import aadhaar_problem, normalize_aadhaar, pan_problem

Gender = Literal["male", "female", "other", "undisclosed"]
DocTypeName = Literal["aadhaar", "pan", "education_certificate", "experience_letter", "photo", "address_proof", "other"]
TaskStatusName = Literal["pending", "in_progress", "done", "not_applicable"]


class _IdNumbers(BaseModel):
    aadhaar_number: str | None = None
    pan_number: str | None = None

    @field_validator("aadhaar_number")
    @classmethod
    def _aadhaar(cls, v: str | None) -> str | None:
        if not v:
            return None
        problem = aadhaar_problem(v)
        if problem:
            raise ValueError(problem)
        return normalize_aadhaar(v)

    @field_validator("pan_number")
    @classmethod
    def _pan(cls, v: str | None) -> str | None:
        if not v:
            return None
        problem = pan_problem(v)
        if problem:
            raise ValueError(problem)
        return v.strip().upper()


# ---- Joiners ----------------------------------------------------------------
MAX_CTC = 10_000_000_000


class JoinerCreate(_IdNumbers):
    full_name: SafeStr = Field(max_length=150)
    email: EmailStr | None = None
    phone: Phone | None = None
    date_of_birth: date | None = None
    gender: Gender | None = None
    designation: SafeStr = Field(max_length=150)
    department_id: int | None = None
    joining_date: date
    annual_ctc: int | None = Field(None, ge=0, le=MAX_CTC)
    requires_experience_letter: bool = True
    manager_id: int | None = None
    technical_lead_id: int | None = None

    @model_validator(mode="after")
    def _dob(self):
        if self.date_of_birth and self.date_of_birth >= self.joining_date:
            raise ValueError("Date of birth must be before the joining date")
        return self


class JoinerUpdate(_IdNumbers):
    full_name: SafeStr | None = Field(None, max_length=150)
    email: EmailStr | None = None
    phone: Phone | None = None
    date_of_birth: date | None = None
    gender: Gender | None = None
    designation: SafeStr | None = Field(None, max_length=150)
    department_id: int | None = None
    joining_date: date | None = None
    annual_ctc: int | None = Field(None, ge=0, le=MAX_CTC)
    requires_experience_letter: bool | None = None


class StepOut(BaseModel):
    id: str
    label: str
    done: bool
    detail: str


class JoinerListItem(BaseModel):
    id: int
    full_name: str
    designation: str
    department: LookupOut | None
    joining_date: date
    status: str
    percent: int
    current_step: str
    current_step_label: str
    employee: EmployeeSummary | None
    manager: EmployeeSummary | None
    documents_to_review: int
    flagged_documents: int
    missing_documents: int
    from_recruitment: bool


class CheckOut(BaseModel):
    key: str
    label: str
    status: Literal["pass", "warn", "fail", "manual"]
    detail: str


class DocumentOut(BaseModel):
    id: int
    doc_type: str
    label: str
    original_filename: str
    content_type: str
    size_bytes: int
    extraction_method: str
    extraction_note: str | None
    checks: list[CheckOut]
    suggestion: Literal["match", "mismatch", "review"]
    text_preview: str | None  # ID numbers masked
    can_open: bool = True  # False: only the status is shown (needs view_sensitive to open)
    status: str
    review_note: str | None
    reviewed_by: UserMini | None
    reviewed_at: datetime | None
    created_at: datetime


class TaskOut(ORMModel):
    id: int
    category: str
    title: str
    status: str
    notes: str
    done_at: datetime | None
    done_by: UserMini | None


class InductionSlot(BaseModel):
    session_id: int
    title: str
    starts_at: datetime
    ends_at: datetime
    location: str | None
    attended: bool | None


class RequiredDoc(BaseModel):
    doc_type: str
    label: str
    status: Literal["missing", "uploaded", "verified", "rejected"]


class JoinerOut(BaseModel):
    id: int
    full_name: str
    email: str | None
    phone: str | None
    date_of_birth: date | None
    gender: str | None
    aadhaar_number: str | None
    pan_number: str | None
    annual_ctc: str | None
    sensitive_masked: bool
    designation: str
    department: LookupOut | None
    joining_date: date
    requires_experience_letter: bool
    status: str
    completed_at: datetime | None
    welcome_sent_at: datetime | None
    percent: int
    current_step: str
    steps: list[StepOut]
    required_documents: list[RequiredDoc]
    documents: list[DocumentOut]
    tasks: list[TaskOut]
    induction: list[InductionSlot]
    technical_lead: UserMini | None
    tech_result: str
    tech_remarks: str
    tech_reviewed_at: datetime | None
    can_edit_technical: bool
    project: LookupOut | None
    site: LookupOut | None
    manager: EmployeeSummary | None
    employee: EmployeeSummary | None
    has_login: bool
    application_id: int | None
    candidate_id: int | None
    created_at: datetime


# ---- Documents, tasks, technical validation, assignment ---------------------
class DocumentReview(BaseModel):
    decision: Literal["verified", "rejected"]
    note: LongText | None = None


class TaskIn(BaseModel):
    category: Literal["technical", "it"]
    title: SafeStr = Field(max_length=150)


class TaskUpdate(BaseModel):
    status: TaskStatusName | None = None
    notes: LongText | None = None
    title: SafeStr | None = Field(None, max_length=150)


class TechnicalUpdate(BaseModel):
    technical_lead_id: int | None = None
    tech_result: Literal["pending", "passed", "failed"] | None = None
    tech_remarks: LongText | None = None


class AssignmentUpdate(BaseModel):
    project_id: int | None = None
    site_id: int | None = None
    manager_id: int | None = None


# ---- Employee record (HRMS entry) ----------------------------------------------
class EmployeeRecordIn(BaseModel):
    employee_code: SafeStr | None = Field(None, max_length=30)  # blank = generate from the Settings format
    first_name: SafeStr = Field(max_length=80)
    last_name: SafeStr | None = Field(None, max_length=80)
    email: EmailStr
    phone: Phone | None = None
    date_of_birth: date | None = None
    gender: Gender | None = None
    department_id: int | None = None
    designation_id: int | None = None
    site_id: int | None = None
    project_id: int | None = None
    manager_id: int | None = None
    joining_date: date
    create_login: bool = False


class EmployeeRecordOut(BaseModel):
    employee_id: int
    employee_code: str
    documents_copied: int
    login_email: str | None
    temporary_password: str | None  # only when email is switched off, shown once


class EmployeeRecordDefaults(BaseModel):
    employee_code: str
    first_name: str
    last_name: str
    email: str | None
    phone: str | None
    date_of_birth: date | None
    gender: str | None
    department_id: int | None
    designation_id: int | None
    site_id: int | None
    project_id: int | None
    manager_id: int | None
    joining_date: date


# ---- Employee code format (Settings) ------------------------------------------------
class CodeFormat(BaseModel):
    prefix: str = Field(min_length=1, max_length=10)
    separator: Literal["", "-", "/"] = "-"
    year: Literal["YYYY", "YY", "none"] = "YYYY"
    digits: int = Field(4, ge=3, le=6)


class CodeFormatOut(CodeFormat):
    example: str
    next_code: str


# ---- Induction ---------------------------------------------------------------------
class SessionIn(BaseModel):
    title: SafeStr = Field(max_length=150)
    description: LongText = ""
    starts_at: datetime
    duration_minutes: int = Field(60, ge=15, le=480)
    location: SafeStr | None = Field(None, max_length=300)
    facilitator_id: int | None = None
    onboarding_ids: list[int] = Field(default_factory=list, max_length=100)
    send_invites: bool = True

    @field_validator("starts_at")
    @classmethod
    def _tz(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("Include a time-zone offset (e.g. 2026-12-01T10:00:00+05:30)")
        return v


class SessionUpdate(BaseModel):
    title: SafeStr | None = Field(None, max_length=150)
    description: LongText | None = None
    starts_at: datetime | None = None
    duration_minutes: int | None = Field(None, ge=15, le=480)
    location: SafeStr | None = Field(None, max_length=300)
    facilitator_id: int | None = None


class Attendee(BaseModel):
    onboarding_id: int
    full_name: str
    designation: str
    attended: bool | None


class SessionOut(BaseModel):
    id: int
    title: str
    description: str
    starts_at: datetime
    ends_at: datetime
    location: str | None
    facilitator: UserMini | None
    attendees: list[Attendee]


class AttendeesIn(BaseModel):
    onboarding_ids: list[int] = Field(min_length=1, max_length=100)
    send_invites: bool = True


class AttendanceMark(BaseModel):
    onboarding_id: int
    attended: bool


# ---- Welcome email -----------------------------------------------------------------
class WelcomeDraft(BaseModel):
    subject: str
    body: str
    source: Literal["ai", "template"]
    to: str | None


class WelcomeSend(BaseModel):
    subject: SafeStr = Field(max_length=200)
    body: LongText = Field(min_length=1)
