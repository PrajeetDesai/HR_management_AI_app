"""
Automatic audit logging.

Hooks SQLAlchemy's `after_flush` event: for every audited model instance that
is inserted, updated or deleted in a flush, an `audit_logs` row is written
*in the same transaction* (so the audit trail can never disagree with the
data). Each row records who (from the request context), what (entity +
action), when, and the old / new column values. Encrypted columns and those in
`__audit_sensitive__` are recorded only as "***", so the audit table never holds
decrypted personal data. Anonymous reports are recorded without who made them.

Business events that are not row changes (logins, exports, downloads) are
written with `log_event()`.
"""
from __future__ import annotations

import enum
import logging
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import event, insert, inspect
from sqlalchemy.orm import Session

from app.core.encryption import Encrypted
from app.core.logging import user_id_ctx
from app.db.base import Base, utcnow
from app.models.misc import AuditLog

logger = logging.getLogger(__name__)
MASK = "***"


@dataclass(frozen=True)
class AuditContext:
    user_id: int | None = None
    user_email: str | None = None
    ip_address: str | None = None
    request_id: str | None = None


audit_ctx: ContextVar[AuditContext] = ContextVar("audit_ctx", default=AuditContext())


def anonymise_request(request: Any) -> None:
    """Anonymous feature (grievance, survey): nothing written from here on - audit rows, log lines -
    says who made this request."""
    audit_ctx.set(AuditContext())
    user_id_ctx.set(None)
    request.state.anonymous = True


_SENSITIVE: dict[type, frozenset[str]] = {}


def sensitive_columns(cls: type) -> frozenset[str]:
    found = _SENSITIVE.get(cls)
    if found is None:
        encrypted = {a.key for a in inspect(cls).column_attrs if isinstance(a.columns[0].type, Encrypted)}
        found = _SENSITIVE[cls] = frozenset(encrypted | set(getattr(cls, "__audit_sensitive__", ())))
    return found


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    return str(value)


def _entity_id(obj: Base) -> str | None:
    # Read the PK from the instance: for brand-new rows the identity key is
    # not assigned yet inside after_flush, but the generated PK value is.
    pk = inspect(obj).mapper.primary_key_from_instance(obj)
    if pk and all(v is not None for v in pk):
        return ",".join(str(v) for v in pk)
    return None


def _column_snapshot(obj: Base) -> dict[str, Any]:
    sensitive = sensitive_columns(type(obj))
    loaded = inspect(obj).dict
    data = {}
    for attr in inspect(obj).mapper.column_attrs:
        if attr.key in sensitive:  # never load or decrypt a value just to hide it
            data[attr.key] = MASK if loaded.get(attr.key, MASK) is not None else None
        else:
            data[attr.key] = _json_safe(getattr(obj, attr.key))
    return data


def _changes(obj: Base) -> tuple[dict, dict]:
    """Return (old, new) dicts containing only the columns that changed."""
    sensitive = sensitive_columns(type(obj))
    state = inspect(obj)
    old, new = {}, {}
    for attr in state.mapper.column_attrs:
        hist = state.attrs[attr.key].history
        if not hist.has_changes():
            continue
        before = hist.deleted[0] if hist.deleted else None
        after = hist.added[0] if hist.added else None
        if before == after:
            continue
        if attr.key in sensitive:
            old[attr.key], new[attr.key] = MASK, MASK + "changed" + MASK
        else:
            old[attr.key], new[attr.key] = _json_safe(before), _json_safe(after)
    # Don't log a row that only bumped updated_at.
    old.pop("updated_at", None)
    new.pop("updated_at", None)
    return old, new


def _is_audited(obj: Any) -> bool:
    return isinstance(obj, Base) and getattr(obj, "__audit_enabled__", True)


def _base_row(action: str, entity_type: str, entity_id: str | None) -> dict[str, Any]:
    ctx = audit_ctx.get()
    return {
        "timestamp": utcnow(),
        "user_id": ctx.user_id,
        "user_email": ctx.user_email,
        "ip_address": ctx.ip_address,
        "request_id": ctx.request_id,
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "old_values": None,
        "new_values": None,
    }


@event.listens_for(Session, "after_flush")
def _after_flush(session: Session, flush_context) -> None:
    rows: list[dict[str, Any]] = []
    for obj in session.new:
        if _is_audited(obj):
            row = _base_row("create", obj.__tablename__, _entity_id(obj))
            row["new_values"] = _column_snapshot(obj)
            rows.append(row)
    for obj in session.dirty:
        if _is_audited(obj) and session.is_modified(obj, include_collections=False):
            old, new = _changes(obj)
            if new:
                row = _base_row("update", obj.__tablename__, _entity_id(obj))
                row["old_values"], row["new_values"] = old, new
                rows.append(row)
    for obj in session.deleted:
        if _is_audited(obj):
            row = _base_row("delete", obj.__tablename__, _entity_id(obj))
            row["old_values"] = _column_snapshot(obj)
            rows.append(row)
    if rows:
        # Core insert on the flush's own connection: same transaction, and no
        # recursive ORM flush.
        session.connection().execute(insert(AuditLog.__table__), rows)


def log_event(
    db: Session,
    action: str,
    entity_type: str,
    entity_id: str | int | None = None,
    details: dict[str, Any] | None = None,
    *,
    user_id: int | None = None,
    user_email: str | None = None,
) -> None:
    """Record a non-CRUD event (login, logout, export, download...). Caller commits."""
    row = _base_row(action, entity_type, str(entity_id) if entity_id is not None else None)
    row["new_values"] = _json_safe(details) if details else None
    if user_id is not None:
        row["user_id"] = user_id
    if user_email is not None:
        row["user_email"] = user_email
    db.execute(insert(AuditLog.__table__), [row])
