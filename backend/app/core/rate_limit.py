"""
Rate limiting.

- `DefaultRateLimitMiddleware` applies RATE_LIMIT_DEFAULT to every API request.
  Signed-in people are counted per account (so a whole office behind one
  internet address doesn't share a limit), everyone else per IP address.
  Health checks and the static frontend files are not limited.
- Sensitive routes (login, password reset) add a stricter per-IP limit with
  `@limiter.limit(...)`.
"""
from __future__ import annotations

import json
from functools import lru_cache

from fastapi import Request
from fastapi.responses import JSONResponse
from limits import RateLimitItem, parse_many
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import settings
from app.core.logging import request_id_ctx, user_id_ctx

TOO_MANY = "Too many requests. Please slow down and try again shortly."

limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=settings.rate_limit_storage_uri,
    enabled=settings.rate_limit_enabled,
    headers_enabled=False,
)


def _body() -> dict:
    return {"detail": TOO_MANY, "code": "rate_limited", "request_id": request_id_ctx.get()}


def rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    return JSONResponse(_body(), status_code=429, headers={"Retry-After": "60"})


@lru_cache
def _items(text: str) -> tuple[RateLimitItem, ...]:
    return tuple(parse_many(text))


class DefaultRateLimitMiddleware:
    """Sits inside RequestContextMiddleware, which has already verified the token."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if (scope["type"] != "http" or not limiter.enabled or not path.startswith(settings.api_prefix)
                or path.startswith(f"{settings.api_prefix}/health")):
            await self.app(scope, receive, send)
            return
        user_id = user_id_ctx.get()
        client = scope.get("client")
        key = f"user:{user_id}" if user_id else f"ip:{client[0] if client else 'unknown'}"
        # A list, not a generator: every configured limit must be counted.
        if all([limiter.limiter.hit(item, "default", key) for item in _items(settings.rate_limit_default)]):
            await self.app(scope, receive, send)
            return
        body = json.dumps(_body()).encode()
        await send({"type": "http.response.start", "status": 429,
                    "headers": [(b"content-type", b"application/json"), (b"retry-after", b"60"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
