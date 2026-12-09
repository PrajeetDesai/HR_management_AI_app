"""
Authentication: login with lockout, token issue/rotation/revocation, password reset.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core import security
from app.core.config import settings
from app.core.errors import AccountLockedError, AppError, AuthError
from app.db.base import utcnow
from app.models.user import PasswordResetToken, RefreshToken, User
from app.services import audit, notifications

logger = logging.getLogger(__name__)
INVALID_CREDENTIALS = "Incorrect email or password."


@dataclass
class TokenPair:
    access_token: str
    refresh_token: str
    refresh_expires: datetime


def _aware(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; treat stored values as UTC."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def normalize_email(email: str) -> str:
    return email.strip().lower()


def issue_tokens(db: Session, user: User) -> TokenPair:
    access = security.create_access_token(user.id, user.role, {"email": user.email})
    refresh, jti, expires = security.create_refresh_token(user.id)
    db.add(RefreshToken(jti=jti, user_id=user.id, expires_at=expires, created_at=utcnow()))
    return TokenPair(access, refresh, expires)


def authenticate(db: Session, email: str, password: str) -> tuple[User, TokenPair]:
    email = normalize_email(email)
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        security.verify_password(password, security.DUMMY_PASSWORD_HASH)  # equalise timing
        audit.log_event(db, "login_failed", "auth", details={"email": email, "reason": "unknown_user"})
        db.commit()
        raise AuthError(INVALID_CREDENTIALS, code="invalid_credentials")

    now = utcnow()
    locked_until = _aware(user.locked_until)
    if locked_until and locked_until > now:
        minutes = max(1, int((locked_until - now).total_seconds() // 60) + 1)
        raise AccountLockedError(
            f"Account locked after too many failed attempts. Try again in {minutes} minute(s) or reset your password."
        )
    if not security.verify_password(password, user.hashed_password):
        user.failed_login_attempts += 1
        details = {"attempt": user.failed_login_attempts}
        if user.failed_login_attempts >= settings.max_failed_login_attempts:
            user.locked_until = now + timedelta(minutes=settings.account_lockout_minutes)
            user.failed_login_attempts = 0
            details["locked_until"] = user.locked_until.isoformat()
            notifications.notify(db, [user.id], "Your account was locked",
                                 "Too many failed sign-in attempts. If this wasn't you, reset your password.",
                                 category="warning")
        audit.log_event(db, "login_failed", "auth", user.id, details, user_id=user.id, user_email=user.email)
        db.commit()
        if user.locked_until and _aware(user.locked_until) > now:
            raise AccountLockedError(
                f"Account locked after too many failed attempts. Try again in {settings.account_lockout_minutes} minutes."
            )
        raise AuthError(INVALID_CREDENTIALS, code="invalid_credentials")

    if not user.is_active:  # only told to someone who knows the password
        raise AuthError("This account is disabled. Contact HR.", code="account_disabled")

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    tokens = issue_tokens(db, user)
    audit.log_event(db, "login", "auth", user.id, user_id=user.id, user_email=user.email)
    db.commit()
    return user, tokens


def refresh(db: Session, refresh_token: str) -> tuple[User, TokenPair]:
    """Rotate: the old refresh token is revoked and a new pair is issued.

    Re-use of an already-revoked token signals theft, so every session for
    that user is revoked.
    """
    try:
        payload = security.decode_token(refresh_token, "refresh")
    except security.TokenError as exc:
        raise AuthError("Session expired. Please sign in again.", code="session_expired") from exc
    record = db.scalar(select(RefreshToken).where(RefreshToken.jti == payload.get("jti")))
    if record is None:
        raise AuthError("Session expired. Please sign in again.", code="session_expired")
    if record.revoked:
        revoke_all(db, record.user_id)
        db.commit()
        logger.warning("Refresh token reuse detected", extra={"target_user": record.user_id})
        raise AuthError("Session expired. Please sign in again.", code="session_expired")
    user = db.get(User, record.user_id)
    if user is None or not user.is_active:
        raise AuthError("Account unavailable.", code="account_disabled")
    record.revoked = True
    tokens = issue_tokens(db, user)
    db.commit()
    return user, tokens


def session_is_active(db: Session, refresh_token: str) -> bool:
    """Can this refresh cookie still continue a session? Checked without using it up.

    An old (already rotated) token gets the same response as in refresh(): every session of that user ends.
    """
    try:
        payload = security.decode_token(refresh_token, "refresh")
    except security.TokenError:
        return False
    record = db.scalar(select(RefreshToken).where(RefreshToken.jti == payload.get("jti")))
    if record is None:
        return False
    if record.revoked:
        revoke_all(db, record.user_id)
        db.commit()
        logger.warning("Refresh token reuse detected", extra={"target_user": record.user_id})
        return False
    user = db.get(User, record.user_id)
    return user is not None and user.is_active


def end_all_sessions(db: Session) -> int:
    """Sign everyone out. `python run.py` does this at every start, so the app opens at the sign-in page."""
    ended = db.execute(delete(RefreshToken)).rowcount or 0
    db.commit()
    return ended


def logout(db: Session, refresh_token: str | None, user: User | None = None) -> None:
    if refresh_token:
        try:
            payload = security.decode_token(refresh_token, "refresh")
            db.execute(update(RefreshToken).where(RefreshToken.jti == payload.get("jti")).values(revoked=True))
        except security.TokenError:
            pass
    if user:
        audit.log_event(db, "logout", "auth", user.id, user_id=user.id, user_email=user.email)
    db.commit()


def token_is_stale(user: User, issued_at: float | None) -> bool:
    """Access tokens issued before the last password change are refused."""
    changed = _aware(user.password_changed_at)
    return changed is not None and (issued_at or 0) < changed.timestamp()


def revoke_all(db: Session, user_id: int) -> None:
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user_id).values(revoked=True))


def validate_new_password(password: str, email: str | None) -> None:
    errors = security.password_policy_errors(password, email=email)
    if errors:
        raise AppError("Password " + "; ".join(errors) + ".", code="weak_password")


def set_password(db: Session, user: User, new_password: str) -> None:
    validate_new_password(new_password, user.email)
    user.hashed_password = security.hash_password(new_password)
    user.password_changed_at = utcnow()
    user.failed_login_attempts = 0
    user.locked_until = None
    revoke_all(db, user.id)
    # Reset links that were sent earlier stop working too.
    db.execute(update(PasswordResetToken).where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
               .values(used_at=utcnow()))


def change_password(db: Session, user: User, current: str, new: str) -> None:
    if not security.verify_password(current, user.hashed_password):
        raise AppError("Current password is incorrect.", code="invalid_password")
    if security.verify_password(new, user.hashed_password):
        raise AppError("New password must be different from the current one.", code="password_reused")
    set_password(db, user, new)
    db.commit()


def request_password_reset(db: Session, email: str) -> str | None:
    """Create a reset token and email it. Always behaves the same for unknown
    emails (no account enumeration). Returns the raw token (for tests only)."""
    user = db.scalar(select(User).where(User.email == normalize_email(email), User.is_active.is_(True)))
    if not user:
        return None
    raw = security.generate_opaque_token()
    db.add(PasswordResetToken(
        user_id=user.id,
        token_hash=security.hash_opaque_token(raw),
        expires_at=utcnow() + timedelta(minutes=settings.password_reset_expire_minutes),
    ))
    link = f"/reset-password?token={raw}"
    body = (f"We received a request to reset your password. The link is valid for "
            f"{settings.password_reset_expire_minutes} minutes. If you didn't ask for this, ignore this email.")
    notifications.queue_email(db, notifications.Email(
        to=user.email,
        subject=f"Reset your {settings.app_name} password",
        text=f"{body}\n\n{notifications.app_url(link)}",
        html=notifications.render_email_html("Reset your password", body, link),
    ))
    audit.log_event(db, "password_reset_requested", "auth", user.id, user_id=user.id, user_email=user.email)
    db.commit()
    return raw


def confirm_password_reset(db: Session, token: str, new_password: str) -> None:
    record = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == security.hash_opaque_token(token)))
    if record is None or record.used_at is not None or _aware(record.expires_at) < utcnow():
        raise AppError("This reset link is invalid or has expired. Request a new one.", code="invalid_reset_token")
    user = db.get(User, record.user_id)
    if user is None:
        raise AppError("This reset link is invalid or has expired.", code="invalid_reset_token")
    set_password(db, user, new_password)
    record.used_at = utcnow()
    audit.log_event(db, "password_reset", "auth", user.id, user_id=user.id, user_email=user.email)
    db.commit()
