"""Engine and session factory. All queries go through the SQLAlchemy ORM or
Core with bound parameters, which protects against SQL injection."""
from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

_engine_kwargs: dict = {"echo": settings.db_echo, "pool_pre_ping": True,
                        "hide_parameters": True}  # logged SQL never shows the values, which are personal data
if settings.database_url.startswith("sqlite"):
    # Used only for tests / quick demos.
    _engine_kwargs["connect_args"] = {"check_same_thread": False}
else:
    _engine_kwargs.update(pool_size=10, max_overflow=20)

engine = create_engine(settings.database_url, **_engine_kwargs)

if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def _sqlite_setup(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")  # SQLite ignores foreign keys unless asked
        dbapi_conn.execute("PRAGMA journal_mode=WAL")  # people can read while someone saves
        dbapi_conn.execute("PRAGMA synchronous=NORMAL")
        dbapi_conn.execute("PRAGMA busy_timeout=10000")  # wait for a lock instead of failing
        dbapi_conn.execute("PRAGMA cache_size=-32000")  # 32 MB page cache

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency: one session per request, always closed."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
