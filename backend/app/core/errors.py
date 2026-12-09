"""
Central error handling.

- `AppError` (and subclasses) are raised by services for expected failures;
  their message is safe to show users.
- Validation errors return a compact, field-by-field 422.
- Any *unexpected* exception is logged in full on the server (with traceback
  and request id) and the client only gets a friendly generic message plus the
  request id to quote to support. Internals never leak to the browser.
"""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import request_id_ctx

logger = logging.getLogger("app.errors")

GENERIC_MESSAGE = "Something went wrong on our side. Please try again, or contact support with the reference ID."


class AppError(Exception):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "bad_request"

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code


class NotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"


class PermissionDeniedError(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "forbidden"


class ConflictError(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = "conflict"


class AuthError(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    code = "unauthorized"


class AccountLockedError(AppError):
    status_code = status.HTTP_423_LOCKED
    code = "account_locked"


# Friendly wording for errors raised by the framework itself.
HTTP_MESSAGES = {
    404: "We couldn't find what you were looking for.",
    405: "That action isn't available here.",
    413: "That's too large. Please choose a smaller file or send less text.",
}


# Friendly wording for values that don't fit (pydantic's error types). {name} is filled from the error's limits.
FIELD_MESSAGES = {
    "missing": "This is required.",
    "string_too_long": "Keep this to {max_length} characters or fewer.",
    "string_type": "Enter text.",
    "string_pattern_mismatch": "This isn't in the expected format.",
    "int_parsing": "Enter a whole number.", "int_type": "Enter a whole number.", "int_from_float": "Enter a whole number.",
    "int_parsing_size": "That number is too large.",
    "float_parsing": "Enter a number.", "float_type": "Enter a number.", "finite_number": "Enter a number.",
    "decimal_parsing": "Enter a number.", "decimal_type": "Enter a number.",
    "bool_parsing": "Choose yes or no.", "bool_type": "Choose yes or no.",
    "greater_than_equal": "Enter {ge} or more.", "greater_than": "Enter more than {gt}.",
    "less_than_equal": "Enter {le} or less.", "less_than": "Enter less than {lt}.",
    "date_type": "Enter a valid date.", "date_parsing": "Enter a valid date.", "date_from_datetime_parsing": "Enter a valid date.",
    "date_from_datetime_inexact": "Enter a valid date.",
    "datetime_type": "Enter a valid date and time.", "datetime_parsing": "Enter a valid date and time.",
    "datetime_from_date_parsing": "Enter a valid date and time.",
    "time_type": "Enter a valid time.", "time_parsing": "Enter a valid time.",
    "enum": "Choose one of: {expected}.", "literal_error": "Choose one of: {expected}.",
    "too_long": "Choose {max_length} or fewer.", "list_type": "Choose from the list.", "dict_type": "This isn't in the expected format.",
    "json_invalid": "The request couldn't be read.",
}


def _field_message(error: dict) -> str:
    kind = error.get("type", "")
    ctx = {k: int(v) if isinstance(v, float) and v.is_integer() else v for k, v in (error.get("ctx") or {}).items()}  # "Enter 1 or more", not 1.0
    if kind in ("string_too_short", "too_short"):
        least = ctx.get("min_length", 1)
        return "This is required." if least <= 1 else f"Enter at least {least} characters." if kind == "string_too_short" else f"Choose at least {least}."
    try:
        return FIELD_MESSAGES[kind].format(**ctx)
    except KeyError:
        return str(error.get("msg", "Invalid value")).removeprefix("Value error, ")


def _body(message: str, code: str, **extra) -> dict:
    return {"detail": message, "code": code, "request_id": request_id_ctx.get(), **extra}


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        if exc.status_code >= 500:
            logger.error("AppError %s: %s", exc.code, exc.message)
        headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
        return JSONResponse(_body(exc.message, exc.code), status_code=exc.status_code, headers=headers)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        message = HTTP_MESSAGES.get(exc.status_code) or (exc.detail if isinstance(exc.detail, str) else "Request failed")
        return JSONResponse(_body(message, f"http_{exc.status_code}"), status_code=exc.status_code,
                            headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        fields = []
        for err in exc.errors():
            loc = [str(p) for p in err.get("loc", []) if p not in ("body", "query", "path")]
            fields.append({"field": ".".join(loc) or "request", "message": _field_message(err)})
        return JSONResponse(
            _body("Please correct the highlighted fields.", "validation_error", errors=fields),
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    @app.exception_handler(IntegrityError)
    async def _integrity(request: Request, exc: IntegrityError):
        # Two people saved the same thing at once, or the record is still used elsewhere.
        logger.warning("Integrity error on %s %s: %s", request.method, request.url.path, str(exc.statement or "")[:80])
        return JSONResponse(_body("This conflicts with an existing record. Please reload and try again.", "conflict"),
                            status_code=409)

    async def _out_of_range(request: Request, exc: Exception):
        logger.warning("Value out of range on %s %s: %s", request.method, request.url.path, type(exc).__name__)
        message = "A number or date is too large or too small."
        return JSONResponse(_body(message, "validation_error", errors=[{"field": "request", "message": message}]),
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT)

    app.add_exception_handler(OverflowError, _out_of_range)
    app.add_exception_handler(DataError, _out_of_range)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(_body(GENERIC_MESSAGE, "internal_error"), status_code=500)
