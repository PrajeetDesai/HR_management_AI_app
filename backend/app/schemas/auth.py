from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, EmailStr, Field

from app.core.permissions import Role
from app.core.security import password_policy_errors
from app.schemas.common import ORMModel, SafeStr


def _strong(value: str) -> str:
    errors = password_policy_errors(value)
    if errors:
        raise ValueError("Password " + "; ".join(errors))
    return value


# A new password that satisfies the strength policy (see security.PASSWORD_RULES).
StrongPassword = Annotated[str, Field(max_length=128), AfterValidator(_strong)]


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class SessionStatus(BaseModel):
    active: bool


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    csrf_token: str
    user: UserMe


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirm(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: StrongPassword


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: StrongPassword


class UserBase(ORMModel):
    id: int
    email: str  # plain str: erased accounts use a non-routable placeholder
    full_name: str
    role: Role
    is_active: bool
    employee_id: int | None = None


class UserMe(UserBase):
    theme_preference: Literal["light", "dark", "system"] = "system"
    photo_url: str | None = None  # the linked employee's profile photo
    permissions: dict[str, list[str]] = {}


class UserOut(UserBase):
    last_login_at: datetime | None = None
    locked_until: datetime | None = None
    failed_login_attempts: int = 0
    created_at: datetime


class UserCreate(BaseModel):
    email: EmailStr
    full_name: SafeStr
    role: Role
    password: StrongPassword
    employee_id: int | None = None


class UserUpdate(BaseModel):
    full_name: SafeStr | None = None
    role: Role | None = None
    is_active: bool | None = None
    employee_id: int | None = None


class PreferencesUpdate(BaseModel):
    theme_preference: Literal["light", "dark", "system"]


class RolePermissionsUpdate(BaseModel):
    permissions: dict[str, list[str]]


TokenResponse.model_rebuild()
