"""
Auth endpoints.

Token strategy:
- access token  -> returned in the JSON body; the SPA keeps it in memory and
                   sends `Authorization: Bearer ...`. Not readable by other
                   sites, and never stored in localStorage.
- refresh token -> httpOnly, SameSite=Strict cookie scoped to /api/v1/auth.
- CSRF          -> the cookie-authenticated endpoints (/refresh, /logout)
                   also require an `X-CSRF-Token` header matching the
                   `hrms_csrf` cookie (double-submit pattern).
"""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Request, Response, status

from app.api.deps import DB, CurrentUser
from app.core.config import settings
from app.core.errors import AuthError, PermissionDeniedError
from app.core.rate_limit import limiter
from app.core.security import PASSWORD_RULES
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    PreferencesUpdate,
    SessionStatus,
    TokenResponse,
    UserMe,
)
from app.schemas.common import Message
from app.services import auth as auth_service
from app.services.auth import TokenPair
from app.services.permissions import permissions_for_role

router = APIRouter(prefix="/auth", tags=["Auth"])

REFRESH_COOKIE = "hrms_refresh"
CSRF_COOKIE = "hrms_csrf"
CSRF_HEADER = "X-CSRF-Token"


def _user_me(db, user) -> UserMe:
    me = UserMe.model_validate(user)
    me.permissions = permissions_for_role(db, user.role)
    me.photo_url = user.employee.photo_url if user.employee else None
    return me


def _set_session_cookies(response: Response, tokens: TokenPair) -> str:
    csrf = secrets.token_urlsafe(32)
    max_age = settings.refresh_token_expire_days * 86400
    response.set_cookie(
        REFRESH_COOKIE, tokens.refresh_token, max_age=max_age, httponly=True,
        secure=settings.cookie_secure, samesite=settings.cookie_samesite, path=f"{settings.api_prefix}/auth",
    )
    # Readable by JS (not httpOnly) so the SPA can echo it in X-CSRF-Token.
    response.set_cookie(
        CSRF_COOKIE, csrf, max_age=max_age, httponly=False,
        secure=settings.cookie_secure, samesite=settings.cookie_samesite, path="/",
    )
    return csrf


def _clear_session_cookies(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path=f"{settings.api_prefix}/auth")
    response.delete_cookie(CSRF_COOKIE, path="/")


def _check_csrf(request: Request) -> None:
    cookie = request.cookies.get(CSRF_COOKIE, "")
    header = request.headers.get(CSRF_HEADER, "")
    if not cookie or not header or not secrets.compare_digest(cookie, header):
        raise PermissionDeniedError("Security check failed. Please reload the page.", code="csrf_failed")


def _token_response(db, user, tokens: TokenPair, response: Response) -> TokenResponse:
    csrf = _set_session_cookies(response, tokens)
    return TokenResponse(
        access_token=tokens.access_token,
        expires_in=settings.access_token_expire_minutes * 60,
        csrf_token=csrf,
        user=_user_me(db, user),
    )


@router.post("/login", response_model=TokenResponse, summary="Sign in with email and password")
@limiter.limit(settings.rate_limit_login)
def login(request: Request, response: Response, body: LoginRequest, db: DB):
    user, tokens = auth_service.authenticate(db, body.email, body.password)
    return _token_response(db, user, tokens, response)


@router.post("/refresh", response_model=TokenResponse, summary="Rotate the refresh cookie and get a new access token")
def refresh(request: Request, response: Response, db: DB):
    _check_csrf(request)
    token = request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise AuthError("Session expired. Please sign in again.", code="session_expired")
    user, tokens = auth_service.refresh(db, token)
    return _token_response(db, user, tokens, response)


@router.get("/session", response_model=SessionStatus, summary="Can this browser continue its session?")
def session_status(request: Request, response: Response, db: DB):
    """Asked when the app opens. Never an error, so a session that has ended (signed out, app restarted, expired)
    leads quietly to the sign-in page; the cookies of an ended session are removed."""
    token = request.cookies.get(REFRESH_COOKIE)
    active = bool(token) and auth_service.session_is_active(db, token)
    if not active:
        _clear_session_cookies(response)
    return SessionStatus(active=active)


@router.post("/logout", response_model=Message)
def logout(request: Request, response: Response, db: DB):
    _check_csrf(request)
    auth_service.logout(db, request.cookies.get(REFRESH_COOKIE))
    _clear_session_cookies(response)
    return Message(detail="Signed out")


@router.post("/password-reset/request", response_model=Message, status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("5/minute")
def password_reset_request(request: Request, body: PasswordResetRequest, db: DB):
    auth_service.request_password_reset(db, body.email)
    # Same response whether or not the account exists (prevents enumeration).
    return Message(detail="If an account exists for that email, a reset link has been sent.")


@router.post("/password-reset/confirm", response_model=Message)
@limiter.limit("10/minute")
def password_reset_confirm(request: Request, body: PasswordResetConfirm, db: DB):
    auth_service.confirm_password_reset(db, body.token, body.new_password)
    return Message(detail="Password updated. You can now sign in.")


@router.post("/change-password", response_model=Message)
def change_password(body: ChangePasswordRequest, user: CurrentUser, db: DB, response: Response):
    auth_service.change_password(db, user, body.current_password, body.new_password)
    _clear_session_cookies(response)  # all sessions revoked; user signs in again
    return Message(detail="Password changed. Please sign in again.")


@router.get("/password-policy", response_model=Message)
def password_policy():
    return Message(detail=PASSWORD_RULES)


@router.get("/me", response_model=UserMe)
def me(user: CurrentUser, db: DB):
    return _user_me(db, user)


@router.patch("/me/preferences", response_model=UserMe, summary="Save UI preferences (theme) for this user")
def update_preferences(body: PreferencesUpdate, user: CurrentUser, db: DB):
    user.theme_preference = body.theme_preference
    db.commit()
    return _user_me(db, user)
