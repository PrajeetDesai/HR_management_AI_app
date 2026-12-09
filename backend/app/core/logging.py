"""
Structured logging with daily file rotation.

- Console handler: human-readable in development, JSON otherwise.
- File handler: JSON lines in logs/app.log, rotated at midnight, keeping
  LOG_RETENTION_DAYS files.
- A request-id contextvar is stamped on every record so all log lines for one
  HTTP request can be correlated (the id is also returned in X-Request-ID).
"""
from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from logging.handlers import TimedRotatingFileHandler

from app.core.config import settings

request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)
user_id_ctx: ContextVar[int | None] = ContextVar("user_id", default=None)

# Attributes present on every LogRecord - anything else passed via `extra=`
# is treated as structured context and emitted as its own JSON key.
_STD_ATTRS = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime"}

# Keys whose values must never reach logs.
_REDACT = {"password", "new_password", "token", "access_token", "refresh_token", "authorization",
           "aadhaar_number", "pan_number", "bank_account_number", "salary_structure"}


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_ctx.get()
        record.user_id = user_id_ctx.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
            "user_id": getattr(record, "user_id", None),
        }
        for key, value in record.__dict__.items():
            if key not in _STD_ATTRS and key not in payload:
                payload[key] = "***" if key.lower() in _REDACT else value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def setup_logging() -> None:
    root = logging.getLogger()
    if getattr(root, "_hrms_configured", False):
        return
    root.setLevel(settings.log_level.upper())
    ctx = ContextFilter()

    console = logging.StreamHandler(sys.stdout)
    console.addFilter(ctx)
    if settings.log_json and settings.environment != "development":
        console.setFormatter(JsonFormatter())
    else:
        console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s [%(request_id)s] %(name)s: %(message)s"))
    root.addHandler(console)

    if settings.environment != "test":
        settings.log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = TimedRotatingFileHandler(
            settings.log_dir / "app.log",
            when="midnight",
            backupCount=settings.log_retention_days,
            encoding="utf-8",
            utc=True,
        )
        file_handler.addFilter(ctx)
        file_handler.setFormatter(JsonFormatter())
        root.addHandler(file_handler)

    # Quieten noisy libraries.
    for noisy in ("uvicorn.access", "httpx", "httpcore", "multipart"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._hrms_configured = True  # type: ignore[attr-defined]
