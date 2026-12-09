"""
ASGI middleware:

RequestContextMiddleware
    - assigns a request id (or accepts a sane incoming X-Request-ID),
    - stores request id, client IP and the caller's identity (decoded from the
      bearer token, no DB hit) in context vars used by logging and the audit
      trail,
    - logs one structured line per request with status and duration.

SecurityHeadersMiddleware (outermost, so error responses get them too)
    - adds standard hardening headers (nosniff, frame-deny, referrer policy,
      a strict CSP on every response, no caching of API data, HSTS in production).

BodyLimitMiddleware
    - caps the size of request bodies; routes that take a file raise the cap
      themselves (max_body_size=UPLOAD_BODY).

JsonGuardMiddleware
    - refuses JSON numbers that aren't real numbers (NaN, Infinity) and bodies
      nested so deeply that they could crash the parser.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid

from starlette.middleware.body_limit import RequestBodyLimitMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings
from app.core.errors import GENERIC_MESSAGE, HTTP_MESSAGES
from app.core.logging import request_id_ctx, user_id_ctx
from app.core.security import TokenError, decode_token
from app.services.audit import AuditContext, audit_ctx

logger = logging.getLogger("app.request")
_REQ_ID_RE = re.compile(r"^[A-Za-z0-9\-]{8,64}$")


def json_response(status: int, message: str, code: str, **extra) -> list[Message]:
    body = json.dumps({"detail": message, "code": code, "request_id": request_id_ctx.get(), **extra}).encode()
    return [{"type": "http.response.start", "status": status,
             "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]},
            {"type": "http.response.body", "body": body}]


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        incoming = headers.get("x-request-id", "")
        request_id = incoming if _REQ_ID_RE.match(incoming) else uuid.uuid4().hex
        client = scope.get("client")
        ip = client[0] if client else None

        user_id = email = None
        auth = headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            try:
                payload = decode_token(auth[7:].strip(), "access")
                user_id, email = int(payload["sub"]), payload.get("email")
            except (TokenError, ValueError, KeyError):
                pass  # the auth dependency will reject it properly

        tokens = (
            request_id_ctx.set(request_id),
            user_id_ctx.set(user_id),
            audit_ctx.set(AuditContext(user_id=user_id, user_email=email, ip_address=ip, request_id=request_id)),
        )
        start = time.perf_counter()
        scope.setdefault("state", {})  # a route can mark the request as anonymous here
        status_holder = {"code": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["code"] = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", request_id.encode()))
            await send(message)

        response_started = False

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send_wrapper(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception:
            # Last-resort handler *inside* the request context, so the full error
            # is logged with its request id and the client gets a friendly 500.
            logging.getLogger("app.errors").exception("Unhandled error on %s %s", scope.get("method"), scope.get("path"))
            if response_started:
                raise
            for message in json_response(500, GENERIC_MESSAGE, "internal_error"):
                await tracking_send(message)
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000, 1)
            path = scope.get("path", "")
            if not path.startswith(("/health", f"{settings.api_prefix}/health")):
                # Anonymous reports and survey answers: log the request, never who made it.
                if scope.get("state", {}).get("anonymous"):
                    user_id_ctx.set(None)
                    ip = None
                logger.info(
                    "%s %s -> %s (%sms)", scope.get("method"), path, status_holder["code"], duration_ms,
                    extra={"method": scope.get("method"), "path": path, "status": status_holder["code"],
                           "duration_ms": duration_ms, "client_ip": ip},
                )
            request_id_ctx.reset(tokens[0])
            user_id_ctx.reset(tokens[1])
            audit_ctx.reset(tokens[2])


_API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
# The HTML/CSS/JS frontend: only our own files may load - no inline scripts,
# no inline style attributes, no third-party origins (strong XSS protection).
_APP_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
            "connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


_version: tuple[str, float] = ("", -1e9)


def frontend_version() -> str:
    """A short code that changes whenever a file of the frontend changes (checked at most every 5 seconds).
    API answers carry it (X-App-Version): a page that is still open after an update reloads itself (api.js)."""
    global _version
    now = time.monotonic()
    if now - _version[1] > 5:
        digest = hashlib.sha256()
        root = settings.frontend_dir
        if root.is_dir():
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    st = path.stat()
                    digest.update(f"{path.relative_to(root).as_posix()}|{st.st_mtime_ns}|{st.st_size};".encode())
        _version = (digest.hexdigest()[:12], now)
    return _version[0]


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        is_api = path.startswith((settings.api_prefix, "/health", "/openapi.json"))
        csp = _API_CSP if is_api else _APP_CSP

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                h = message.setdefault("headers", [])
                h.append((b"x-content-type-options", b"nosniff"))
                h.append((b"x-frame-options", b"DENY"))
                h.append((b"referrer-policy", b"strict-origin-when-cross-origin"))
                h.append((b"permissions-policy", b"camera=(), microphone=(), geolocation=()"))
                h.append((b"cross-origin-opener-policy", b"same-origin"))
                h.append((b"content-security-policy", csp.encode()))
                if is_api:  # personal data must not stay in browser or proxy caches
                    h[:] = [(k, v) for k, v in h if k.lower() != b"cache-control"]
                    h.append((b"cache-control", b"no-store"))
                    h.append((b"x-app-version", frontend_version().encode()))
                elif not any(k.lower() == b"cache-control" for k, _ in h):
                    # The app's own files: kept by the browser, but checked with the server (ETag) before each use,
                    # so an update shows at once instead of after hours (browsers guess a lifetime when none is given).
                    h.append((b"cache-control", b"no-cache"))
                if settings.is_production:
                    h.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
            await send(message)

        await self.app(scope, receive, send_wrapper)


class BodyLimitMiddleware:
    """Starlette's limit answers with plain text; people get the usual message and reference instead."""

    def __init__(self, app: ASGIApp, max_body_size: int):
        self.app = RequestBodyLimitMiddleware(app, max_body_size=max_body_size)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        replaced = False

        async def friendly(message: Message) -> None:
            nonlocal replaced
            if message["type"] == "http.response.start" and message["status"] == 413 and any(
                    k.lower() == b"content-type" and v.startswith(b"text/plain") for k, v in message.get("headers", [])):
                replaced = True
                for out in json_response(413, HTTP_MESSAGES[413], "http_413"):
                    await send(out)
            elif not replaced:
                await send(message)

        await self.app(scope, receive, friendly)


class _NotANumber(ValueError):
    pass


def _reject_constant(name: str):
    raise _NotANumber(name)


class JsonGuardMiddleware:
    """Python's JSON parser accepts NaN and Infinity; a database column or a JSON
    response can't hold them, so they are refused here with a clear 422."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH", "DELETE"):
            await self.app(scope, receive, send)
            return
        content_type = next((v for k, v in scope.get("headers", []) if k.lower() == b"content-type"), b"").lower()
        if b"json" not in content_type:
            await self.app(scope, receive, send)
            return
        chunks: list[bytes] = []
        while True:  # the size is already capped by the request body limit
            message = await receive()
            if message["type"] != "http.request":
                break
            chunks.append(message.get("body", b""))
            if not message.get("more_body"):
                break
        body = b"".join(chunks)
        error = None
        if b"NaN" in body or b"Infinity" in body:
            try:
                json.loads(body, parse_constant=_reject_constant)
            except _NotANumber:
                error = "Numbers must be real numbers (not NaN or Infinity)."
            except ValueError:
                pass  # malformed JSON: FastAPI reports it
        try:
            if body[:1] in (b"[", b"{") and body.count(b"[") + body.count(b"{") > 500:
                json.loads(body)
        except RecursionError:
            error = "The request is nested too deeply."
        except ValueError:
            pass
        if error:
            for out in json_response(422, error, "validation_error", errors=[{"field": "request", "message": error}]):
                await send(out)
            return
        sent = False

        async def replay() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)
