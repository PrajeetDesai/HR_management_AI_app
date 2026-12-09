"""Declarative base and shared column mixins."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, MetaData, event, func, inspect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.orm.attributes import set_committed_value

# Deterministic constraint names make Alembic migrations stable across DBs.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    # Fields that the audit logger should never record in plain text.
    __audit_sensitive__: tuple[str, ...] = ()
    # Set False on a model to skip automatic audit logging (e.g. the audit table itself).
    __audit_enabled__: bool = True


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, server_default=func.now(), nullable=False
    )


# ---------------------------------------------------------------------------
# SQLite stores DateTime(timezone=True) without the offset, so values load back
# *naive*. They are UTC (we only ever write aware UTC values), but the API would
# then send "2026-12-04T05:30:00" with no "Z" and browsers would read it as local
# time. Mark naive values as UTC whenever rows are loaded or refreshed, so every
# database (SQLite and PostgreSQL) returns the same aware datetimes.
# ---------------------------------------------------------------------------
_TZ_COLUMNS: dict[type, tuple[str, ...]] = {}


def _tz_columns(cls: type) -> tuple[str, ...]:
    cols = _TZ_COLUMNS.get(cls)
    if cols is None:
        mapper = inspect(cls)
        cols = tuple(attr.key for attr in mapper.column_attrs
                     if isinstance(attr.columns[0].type, DateTime) and attr.columns[0].type.timezone)
        _TZ_COLUMNS[cls] = cols
    return cols


def _mark_utc(target, *_args) -> None:
    state = target.__dict__
    for key in _tz_columns(type(target)):
        value = state.get(key)
        if isinstance(value, datetime) and value.tzinfo is None:
            set_committed_value(target, key, value.replace(tzinfo=timezone.utc))


event.listen(Base, "load", _mark_utc, propagate=True)
event.listen(Base, "refresh", _mark_utc, propagate=True)
