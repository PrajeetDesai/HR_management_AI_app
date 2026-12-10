"""Request/response schemas for the recruitment module."""
from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, EmailStr, Field, field_validator, model_validator

from app.schemas.common import LongText, ORMModel, Phone, SafeStr


def _clean_skills(values: list[str]) -> list[str]:
    out: list[str] = []
    for v in values:
        v = " ".join(str(v).split())[:80]
        if v and "<" not in v and ">" not in v and v.lower() not in {o.lower() for o in out}:
            out.append(v)
    return out[:60]


SkillList = Annotated[list[str], AfterValidator(_clean_skills)]
EmploymentType = Literal["full_time", "part_time", "contract", "internship"]
StageName = Literal["applied", "screened", "interview", "offer", "joined", "rejected"]

MAX_SALARY = 10_000_000_000  # annual, INR


class UserMini(ORMModel):
    id: int
    full_name: str
    email: str
    role: str


# ---- Jobs -------------------------------------------------------------------
class JobBase(BaseModel):
    title: SafeStr = Field(max_length=150)
    department_id: int | None = None
    location: SafeStr | None = Field(None, max_length=120)
    remote_ok: bool = False
    employment_type: EmploymentType = "full_time"
    openings: int = Field(1, ge=1, le=500)
    experience_min: float = Field(0, ge=0, le=50)
    experience_max: float | None = Field(None, ge=0, le=50)
    salary_min: int | None = Field(None, ge=0, le=MAX_SALARY)
    salary_max: int | None = Field(None, ge=0, le=MAX_SALARY)
    skills_required: SkillList = []
    skills_preferred: SkillList = []
    description: LongText = ""
    hiring_manager_id: int | None = None

    @model_validator(mode="after")
    def _ranges(self):
        if self.experience_max is not None and self.experience_max < self.experience_min:
            raise ValueError("Maximum experience must be at least the minimum")
        if self.salary_min and self.salary_max and self.salary_max < self.salary_min:
            raise ValueError("Maximum budget must be at least the minimum")
        return self


class JobCreate(JobBase):
    pass


class JobUpdate(BaseModel):
    title: SafeStr | None = Field(None, max_length=150)
    department_id: int | None = None
    location: SafeStr | None = Field(None, max_length=120)
    remote_ok: bool | None = None
    employment_type: EmploymentType | None = None
    openings: int | None = Field(None, ge=1, le=500)
    experience_min: float | None = Field(None, ge=0, le=50)
    experience_max: float | None = Field(None, ge=0, le=50)
    salary_min: int | None = Field(None, ge=0, le=MAX_SALARY)
    salary_max: int | None = Field(None, ge=0, le=MAX_SALARY)
    skills_required: SkillList | None = None
    skills_preferred: SkillList | None = None
    description: LongText | None = None
    hiring_manager_id: int | None = None


class LookupMini(ORMModel):
    id: int
    name: str


class JobOut(ORMModel):
    id: int
    code: str
    title: str
    department: LookupMini | None
    location: str | None
    remote_ok: bool
    employment_type: str
    openings: int
    experience_min: float
    experience_max: float | None
    salary_min: int | None
    salary_max: int | None
    skills_required: list[str]
    skills_preferred: list[str]
    description: str
    status: str
    hiring_manager: UserMini | None
    created_by_id: int | None
    approval_request_id: int | None
    created_at: datetime
    updated_at: datetime
    stage_counts: dict[str, int] = {}


class JobStatusChange(BaseModel):
    status: Literal["open", "on_hold", "closed"]


class JDGenerateRequest(BaseModel):
    title: SafeStr = Field(max_length=150)
    department: SafeStr | None = None
    location: SafeStr | None = None
    remote_ok: bool = False
    employment_type: EmploymentType = "full_time"
    experience_min: float | None = Field(None, ge=0, le=50)
    experience_max: float | None = Field(None, ge=0, le=50)
    skills: SkillList = []
    skills_preferred: SkillList = []
    notes: LongText | None = Field(None, max_length=1000)


class TextDraft(BaseModel):
    text: str
    source: Literal["ai", "template"]


# ---- Panel ------------------------------------------------------------------
class PanelMemberIn(BaseModel):
    user_id: int
    panel_role: SafeStr = Field("Interviewer", max_length=60)
    availability_notes: LongText = ""


class PanelMemberUpdate(BaseModel):
    panel_role: SafeStr | None = Field(None, max_length=60)
    availability_notes: LongText | None = None


class PanelMemberOut(ORMModel):
    id: int
    job_id: int
    user: UserMini
    panel_role: str
    availability_notes: str
    updated_at: datetime


# ---- Vendors ----------------------------------------------------------------
class VendorIn(BaseModel):
    name: SafeStr = Field(max_length=150)
    website: SafeStr | None = Field(None, max_length=200)
    email: EmailStr | None = None
    phone: Phone | None = None
    fee_percent: float | None = Field(None, ge=0, le=100)
    is_active: bool = True
    notes: LongText = ""


class VendorUpdate(BaseModel):
    name: SafeStr | None = Field(None, max_length=150)
    website: SafeStr | None = Field(None, max_length=200)
    email: EmailStr | None = None
    phone: Phone | None = None
    fee_percent: float | None = Field(None, ge=0, le=100)
    is_active: bool | None = None
    notes: LongText | None = None


class VendorContactIn(BaseModel):
    name: SafeStr = Field(max_length=120)
    email: EmailStr | None = None
    phone: Phone | None = None
    title: SafeStr | None = Field(None, max_length=100)


class VendorContactOut(ORMModel):
    id: int
    name: str
    email: str | None
    phone: str | None
    title: str | None


class VendorNoteIn(BaseModel):
    body: LongText = Field(min_length=1)


class VendorNoteOut(ORMModel):
    id: int
    body: str
    author: UserMini | None
    created_at: datetime


class VendorOut(ORMModel):
    id: int
    name: str
    website: str | None
    email: str | None
    phone: str | None
    fee_percent: float | None
    is_active: bool
    notes: str
    created_at: datetime
    candidate_count: int = 0
    hired_count: int = 0


class VendorDetail(VendorOut):
    contacts: list[VendorContactOut]
    note_log: list[VendorNoteOut]


# ---- Candidates ---------------------------------------------------------------
class CandidateIn(BaseModel):
    full_name: SafeStr = Field(max_length=150)
    email: EmailStr | None = None
    phone: Phone | None = None
    location: SafeStr | None = Field(None, max_length=120)
    current_title: SafeStr | None = Field(None, max_length=150)
    current_company: SafeStr | None = Field(None, max_length=150)
    total_experience: float | None = Field(None, ge=0, le=50)
    skills: SkillList = []
    education: SkillList = []
    expected_salary: int | None = Field(None, ge=0, le=MAX_SALARY)
    current_salary: int | None = Field(None, ge=0, le=MAX_SALARY)
    notice_period_days: int | None = Field(None, ge=0, le=365)
    source: Literal["manual", "resume_upload", "job_portal", "vendor", "referral"] = "manual"
    source_detail: SafeStr | None = Field(None, max_length=120)
    vendor_id: int | None = None
    consent: bool = False
    job_id: int | None = None  # optionally add straight to a job's pipeline

    @model_validator(mode="after")
    def _contact(self):
        if not self.email and not self.phone:
            raise ValueError("Enter an email or a phone number")
        return self


class CandidateUpdate(BaseModel):
    full_name: SafeStr | None = Field(None, max_length=150)
    email: EmailStr | None = None
    phone: Phone | None = None
    location: SafeStr | None = Field(None, max_length=120)
    current_title: SafeStr | None = Field(None, max_length=150)
    current_company: SafeStr | None = Field(None, max_length=150)
    total_experience: float | None = Field(None, ge=0, le=50)
    skills: SkillList | None = None
    education: SkillList | None = None
    expected_salary: int | None = Field(None, ge=0, le=MAX_SALARY)
    current_salary: int | None = Field(None, ge=0, le=MAX_SALARY)
    notice_period_days: int | None = Field(None, ge=0, le=365)
    source_detail: SafeStr | None = Field(None, max_length=120)
    vendor_id: int | None = None
    consent: bool | None = None


class CandidateOut(ORMModel):
    id: int
    full_name: str
    email: str | None
    phone: str | None
    location: str | None
    current_title: str | None
    current_company: str | None
    total_experience: float | None
    skills: list[str]
    education: list[str]
    expected_salary: int | None
    current_salary: int | None
    notice_period_days: int | None
    source: str
    source_detail: str | None
    vendor: LookupMini | None
    consent_at: datetime | None
    created_at: datetime
    updated_at: datetime
    masked: bool = False
    application_count: int = 0


class CandidateDocumentOut(ORMModel):
    id: int
    candidate_id: int
    category: str
    original_filename: str
    content_type: str
    size_bytes: int
    created_at: datetime


class ImportSummary(BaseModel):
    created: int
    merged: int
    failed: list[dict]
    candidate_ids: list[int]
    added_to_job: int = 0


class SkillIn(BaseModel):
    name: SafeStr = Field(max_length=80)
    aliases: SkillList = []
    category: SafeStr = Field("general", max_length=40)


class SkillOut(ORMModel):
    id: int
    name: str
    aliases: list[str]
    category: str


# ---- Applications ---------------------------------------------------------------
class StageHistoryOut(ORMModel):
    id: int
    from_stage: str | None
    to_stage: str
    note: str | None
    changed_by: UserMini | None
    changed_at: datetime


class CandidateMini(ORMModel):
    id: int
    full_name: str
    current_title: str | None
    location: str | None
    total_experience: float | None
    skills: list[str]


class JobMini(ORMModel):
    id: int
    code: str
    title: str
    status: str


class ApplicationCard(ORMModel):
    """An application on the hiring board."""

    id: int
    job: JobMini
    candidate: CandidateMini
    stage: str
    shortlisted: bool
    score: float | None
    stage_changed_at: datetime
    created_at: datetime
    feedback_avg: float | None = None
    has_accepted_offer: bool = False


class ApplicationOut(ApplicationCard):
    score_details: dict | None
    scored_at: datetime | None
    rejection_reason: str | None
    history: list[StageHistoryOut] = []


class AddCandidates(BaseModel):
    candidate_ids: list[int] = Field(min_length=1, max_length=200)
    note: LongText | None = None


class StageMove(BaseModel):
    stage: StageName
    note: LongText | None = None
    reason: LongText | None = None


class EmailDraftRequest(BaseModel):
    kind: Literal["status_update", "reminder", "general_reminder", "rejection", "interview_invite"]
    interview_id: int | None = None
    use_ai: bool = True  # False: the template straight away (a local AI model can take minutes)


class EmailDraftOut(BaseModel):
    subject: str
    body: str
    source: Literal["ai", "template"]


class EmailSend(BaseModel):
    kind: Literal["status_update", "reminder", "general_reminder", "rejection", "interview_invite", "custom"] = "custom"
    subject: SafeStr = Field(max_length=200)
    body: LongText = Field(min_length=1)
    ai_drafted: bool = False


class CommunicationOut(ORMModel):
    id: int
    candidate_id: int
    application_id: int | None
    kind: str
    subject: str
    body: str
    ai_drafted: bool
    sent_by: UserMini | None
    sent_at: datetime


# ---- Interviews -----------------------------------------------------------------
class InterviewIn(BaseModel):
    application_id: int
    round_name: SafeStr = Field("Interview", max_length=80)
    starts_at: datetime
    duration_minutes: int = Field(60, ge=15, le=480)
    mode: Literal["video", "in_person", "phone"] = "video"
    location: SafeStr | None = Field(None, max_length=300)
    panel_user_ids: list[int] = Field(min_length=1, max_length=10)
    notes: LongText | None = None
    send_invite: bool = True

    @field_validator("starts_at")
    @classmethod
    def _tz(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("Include a time-zone offset (e.g. 2026-12-01T10:00:00+05:30)")
        return v


class InterviewCheck(BaseModel):
    application_id: int
    starts_at: datetime
    duration_minutes: int = Field(60, ge=15, le=480)
    panel_user_ids: list[int] = Field(default_factory=list, max_length=10)
    exclude_interview_id: int | None = None


class InterviewUpdate(BaseModel):
    status: Literal["scheduled", "completed", "cancelled"] | None = None
    starts_at: datetime | None = None
    duration_minutes: int | None = Field(None, ge=15, le=480)
    location: SafeStr | None = Field(None, max_length=300)
    notes: LongText | None = None
    send_invite: bool = True


class FeedbackIn(BaseModel):
    ratings: dict[Literal["technical", "communication", "problem_solving", "culture_fit"], int]
    recommendation: Literal["strong_yes", "yes", "no", "strong_no"]
    comments: LongText = ""

    @field_validator("ratings")
    @classmethod
    def _ratings(cls, v: dict) -> dict:
        if not v:
            raise ValueError("Rate at least one area")
        for key, score in v.items():
            if not 1 <= int(score) <= 5:
                raise ValueError(f"{key} must be between 1 and 5")
        return v


class FeedbackOut(ORMModel):
    id: int
    interview_id: int
    reviewer: UserMini | None
    ratings: dict
    overall: float
    recommendation: str
    comments: str
    created_at: datetime


class InterviewOut(ORMModel):
    id: int
    application_id: int
    candidate: CandidateMini
    job: JobMini
    round_name: str
    starts_at: datetime
    ends_at: datetime
    mode: str
    location: str | None
    status: str
    panel: list[UserMini]
    feedback: list[FeedbackOut]
    notes: str | None
    can_give_feedback: bool = False


# ---- Offers -------------------------------------------------------------------
class OfferIn(BaseModel):
    designation: SafeStr = Field(max_length=150)
    annual_ctc: int = Field(gt=0, le=MAX_SALARY)
    joining_date: date
    expires_on: date | None = None
    body: LongText | None = None  # defaults to the offer template

    @model_validator(mode="after")
    def _dates(self):
        if self.expires_on and self.expires_on > self.joining_date:
            raise ValueError("The offer should expire before the joining date")
        return self


class OfferUpdate(BaseModel):
    designation: SafeStr | None = Field(None, max_length=150)
    annual_ctc: int | None = Field(None, gt=0, le=MAX_SALARY)
    joining_date: date | None = None
    expires_on: date | None = None
    body: LongText | None = None


class OfferOut(ORMModel):
    id: int
    application_id: int
    designation: str
    annual_ctc: int
    joining_date: date
    expires_on: date | None
    body: str
    status: str
    approval_request_id: int | None
    document: CandidateDocumentOut | None
    sent_at: datetime | None
    responded_at: datetime | None
    created_at: datetime


class OfferResponse(BaseModel):
    decision: Literal["accepted", "declined"]
    note: LongText | None = None


class OfferTemplateIn(BaseModel):
    body: LongText = Field(min_length=20)


class SendOffer(BaseModel):
    subject: SafeStr | None = Field(None, max_length=200)
    message: LongText | None = None
