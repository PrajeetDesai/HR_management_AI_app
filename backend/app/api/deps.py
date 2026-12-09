"""Shared FastAPI dependencies: DB session, current user, permission guards."""
from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AuthError, PermissionDeniedError
from app.core.permissions import Action, Module, Role
from app.core.security import TokenError, decode_token
from app.db.session import get_db
from app.models.user import User
from app.services.auth import token_is_stale
from app.services.permissions import has_permission

bearer_scheme = HTTPBearer(auto_error=False, description="Paste the access_token from POST /auth/login")

DB = Annotated[Session, Depends(get_db)]


def get_current_user(
    db: DB,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> User:
    if creds is None:
        raise AuthError("Please sign in to continue.", code="not_authenticated")
    try:
        payload = decode_token(creds.credentials, "access")
    except TokenError as exc:
        raise AuthError("Your session has expired. Please sign in again.", code="token_invalid") from exc
    user = db.get(User, int(payload["sub"]))
    if user is None or not user.is_active:
        raise AuthError("Account unavailable.", code="account_disabled")
    if token_is_stale(user, payload.get("iat")):
        raise AuthError("Your session has expired. Please sign in again.", code="token_invalid")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_permission(module: Module, action: Action) -> Callable[..., User]:
    """Dependency factory: `user: User = Depends(require_permission(Module.EMPLOYEES, Action.VIEW))`."""

    def guard(user: CurrentUser, db: DB) -> User:
        if not has_permission(db, user.role, module, action):
            raise PermissionDeniedError(f"You don't have permission to {action.value} {module.value.replace('_', ' ')}.")
        return user

    guard.__name__ = f"require_{module.value}_{action.value}"
    guard.permission = (module, action)  # read by the tests that check every route against the permission matrix
    return guard


def require_roles(*roles: Role) -> Callable[..., User]:
    def guard(user: CurrentUser) -> User:
        if user.role not in roles:
            raise PermissionDeniedError("You don't have access to this area.")
        return user

    guard.__name__ = "require_roles"
    guard.roles = frozenset(roles)
    return guard


# Largest request accepted by routes that receive one file (the file itself is checked against MAX_UPLOAD_SIZE_MB).
UPLOAD_BODY = settings.max_upload_bytes + 256 * 1024


def client_ip(request: Request) -> str | None:
    # Behind a reverse proxy run uvicorn with --proxy-headers --forwarded-allow-ips=<proxy ip>
    return request.client.host if request.client else None
