"""
Password hashing, password-strength rules and JWT helpers.

- Passwords are hashed with bcrypt (cost factor from settings).
- Access tokens are short-lived JWTs sent in the Authorization header.
- Refresh tokens are longer-lived JWTs stored in an httpOnly cookie; each has
  a unique `jti` persisted in the DB so it can be revoked (logout, rotation).
"""
from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt

from app.core.config import settings

# bcrypt only uses the first 72 bytes of input; we reject longer passwords
# in validation, and truncate defensively here so behaviour is explicit.
_BCRYPT_MAX_BYTES = 72


# ---------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    pw = password.encode("utf-8")[:_BCRYPT_MAX_BYTES]
    return bcrypt.hashpw(pw, bcrypt.gensalt(rounds=settings.bcrypt_rounds)).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8")[:_BCRYPT_MAX_BYTES], hashed.encode("utf-8"))
    except ValueError:
        return False


# A precomputed hash used to keep login timing constant for unknown emails.
DUMMY_PASSWORD_HASH = bcrypt.hashpw(b"timing-equaliser", bcrypt.gensalt(rounds=4)).decode()

PASSWORD_RULES = (
    "At least 10 characters, with an uppercase letter, a lowercase letter, "
    "a digit and a special character. Max 72 characters."
)


def password_policy_errors(password: str, *, email: str | None = None) -> list[str]:
    """Return a list of human-readable reasons the password is too weak."""
    errors: list[str] = []
    if len(password) < 10:
        errors.append("must be at least 10 characters")
    if len(password.encode("utf-8")) > _BCRYPT_MAX_BYTES:
        errors.append("must be at most 72 bytes")
    if not re.search(r"[A-Z]", password):
        errors.append("must contain an uppercase letter")
    if not re.search(r"[a-z]", password):
        errors.append("must contain a lowercase letter")
    if not re.search(r"\d", password):
        errors.append("must contain a digit")
    if not re.search(r"[^A-Za-z0-9]", password):
        errors.append("must contain a special character")
    if email and email.split("@")[0].lower() in password.lower():
        errors.append("must not contain your email name")
    return errors


# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------
def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_access_token(user_id: int, role: str, extra: dict[str, Any] | None = None) -> str:
    payload = {
        "sub": str(user_id),
        "role": role,
        "type": "access",
        "iat": _now().timestamp(),  # with fractions, to compare with the time of a password change
        "exp": _now() + timedelta(minutes=settings.access_token_expire_minutes),
        **(extra or {}),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_refresh_token(user_id: int) -> tuple[str, str, datetime]:
    """Return (token, jti, expires_at). Caller persists jti for revocation."""
    jti = uuid.uuid4().hex
    expires = _now() + timedelta(days=settings.refresh_token_expire_days)
    payload = {"sub": str(user_id), "type": "refresh", "jti": jti, "iat": _now(), "exp": expires}
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, jti, expires


class TokenError(Exception):
    """Raised for any invalid, expired or wrong-type token."""


def decode_token(token: str, expected_type: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "sub", "type"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("Token expired") from exc
    except jwt.PyJWTError as exc:
        raise TokenError("Invalid token") from exc
    if payload.get("type") != expected_type:
        raise TokenError("Wrong token type")
    return payload


# ---------------------------------------------------------------------------
# Opaque tokens (password reset, CSRF)
# ---------------------------------------------------------------------------
def generate_opaque_token() -> str:
    return secrets.token_urlsafe(32)


def hash_opaque_token(token: str) -> str:
    """Store only a SHA-256 of reset tokens, so a DB leak can't be replayed."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
