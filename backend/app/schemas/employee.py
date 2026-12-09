from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.core.encryption import mask_aadhaar, mask_pan, mask_tail
from app.models.employee import Employee, EmployeeStatus
from app.schemas.common import ORMModel, Phone, SafeStr


MAX_AMOUNT = 10_000_000_000  # INR


class LookupOut(ORMModel):
    id: int
    name: str
    code: str | None = None


class LookupCreate(BaseModel):
    name: SafeStr = Field(max_length=120)
    code: SafeStr | None = Field(None, max_length=30)


class SalaryStructure(BaseModel):
    """Monthly components in INR, plus annual CTC."""

    ctc_annual: float = Field(ge=0, le=MAX_AMOUNT)
    basic: float = Field(0, ge=0, le=MAX_AMOUNT)
    hra: float = Field(0, ge=0, le=MAX_AMOUNT)
    special_allowance: float = Field(0, ge=0, le=MAX_AMOUNT)
    other_allowances: float = Field(0, ge=0, le=MAX_AMOUNT)
    pf_employer: float = Field(0, ge=0, le=MAX_AMOUNT)
    currency: Literal["INR"] = "INR"


class _SensitiveIn(BaseModel):
    aadhaar_number: str | None = None
    pan_number: str | None = None
    bank_account_number: str | None = None
    bank_ifsc: str | None = None
    bank_name: SafeStr | None = Field(None, max_length=120)
    salary_structure: SalaryStructure | None = None

    @field_validator("aadhaar_number")
    @classmethod
    def _aadhaar(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        digits = re.sub(r"\s", "", v)
        if not re.fullmatch(r"[2-9]\d{11}", digits):
            raise ValueError("Aadhaar must be 12 digits and not start with 0 or 1")
        return digits

    @field_validator("pan_number")
    @classmethod
    def _pan(cls, v: str | None) -> str | None:
        if not v:
            return None
        v = v.strip().upper()
        if not re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]", v):
            raise ValueError("PAN must look like ABCDE1234F")
        return v

    @field_validator("bank_account_number")
    @classmethod
    def _account(cls, v: str | None) -> str | None:
        if not v:
            return None
        v = v.strip()
        if not re.fullmatch(r"\d{9,18}", v):
            raise ValueError("Bank account number must be 9-18 digits")
        return v

    @field_validator("bank_ifsc")
    @classmethod
    def _ifsc(cls, v: str | None) -> str | None:
        if not v:
            return None
        v = v.strip().upper()
        if not re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", v):
            raise ValueError("IFSC must look like HDFC0001234")
        return v


class EmployeeCreate(_SensitiveIn):
    employee_code: SafeStr = Field(max_length=30)
    first_name: SafeStr = Field(max_length=80)
    last_name: SafeStr | None = Field(None, max_length=80)
    email: EmailStr
    phone: Phone | None = None
    address: SafeStr | None = None
    date_of_birth: date | None = None
    gender: Literal["male", "female", "other", "undisclosed"] | None = None
    department_id: int | None = None
    designation_id: int | None = None
    site_id: int | None = None
    project_id: int | None = None
    manager_id: int | None = None
    joining_date: date
    status: EmployeeStatus = EmployeeStatus.ACTIVE

    @model_validator(mode="after")
    def _dates(self):
        if self.date_of_birth and self.date_of_birth >= self.joining_date:
            raise ValueError("Date of birth must be before joining date")
        return self


class EmployeeUpdate(_SensitiveIn):
    """All fields optional (PATCH semantics)."""

    first_name: SafeStr | None = Field(None, max_length=80)
    last_name: SafeStr | None = Field(None, max_length=80)
    email: EmailStr | None = None
    phone: Phone | None = None
    address: SafeStr | None = None
    date_of_birth: date | None = None
    gender: Literal["male", "female", "other", "undisclosed"] | None = None
    department_id: int | None = None
    designation_id: int | None = None
    site_id: int | None = None
    project_id: int | None = None
    manager_id: int | None = None
    joining_date: date | None = None
    exit_date: date | None = None
    status: EmployeeStatus | None = None


class EmployeeSummary(ORMModel):
    id: int
    employee_code: str
    full_name: str
    photo_url: str | None = None


class PhotoOut(BaseModel):
    photo_url: str | None


class EmployeeOut(ORMModel):
    id: int
    employee_code: str
    first_name: str
    last_name: str
    full_name: str
    photo_url: str | None = None
    email: str
    phone: str | None
    address: str | None = None
    date_of_birth: date | None = None
    gender: str | None = None
    department: LookupOut | None
    designation: LookupOut | None
    site: LookupOut | None
    project: LookupOut | None
    manager: EmployeeSummary | None
    joining_date: date
    exit_date: date | None
    status: EmployeeStatus
    anonymized: bool
    # Sensitive (masked unless the caller has VIEW_SENSITIVE)
    aadhaar_number: str | None = None
    pan_number: str | None = None
    bank_account_number: str | None = None
    bank_ifsc: str | None = None
    bank_name: str | None = None
    salary_structure: dict | None = None
    sensitive_masked: bool = True
    created_at: datetime
    updated_at: datetime

    @classmethod
    def build(cls, emp: Employee, *, reveal: bool) -> EmployeeOut:
        out = cls.model_validate(emp)
        if not reveal:
            out.aadhaar_number = mask_aadhaar(emp.aadhaar_number)
            out.pan_number = mask_pan(emp.pan_number)
            out.bank_account_number = mask_tail(emp.bank_account_number)
            out.bank_ifsc = mask_tail(emp.bank_ifsc, visible=4)
            out.salary_structure = {"masked": True} if emp.salary_structure else None
            out.sensitive_masked = True
        else:
            out.sensitive_masked = False
        return out


class EmployeeListItem(ORMModel):
    id: int
    employee_code: str
    full_name: str
    photo_url: str | None = None
    email: str
    phone: str | None
    department: LookupOut | None
    designation: LookupOut | None
    site: LookupOut | None
    project: LookupOut | None
    manager: EmployeeSummary | None
    joining_date: date
    status: EmployeeStatus
