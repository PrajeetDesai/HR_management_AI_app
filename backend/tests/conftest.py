"""
Test fixtures.

Tests run against a throw-away SQLite file so they need no PostgreSQL server.
All models use portable SQLAlchemy types, so behaviour matches PostgreSQL for
everything exercised here. (CI can point DATABASE_URL at Postgres instead.)

Environment variables are set *before* the app is imported, because settings
are read once at import time.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="hrms-tests-"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(_TMP / 'test.db').as_posix()}")
os.environ.update({
    "ENVIRONMENT": "test",
    "JWT_SECRET_KEY": "test-secret-key-that-is-long-enough-for-hs256-signing",
    "FIELD_ENCRYPTION_KEYS": "u7t1H2fLr8bCwnk4Qn2Jb0m9mQ1kV3o0YpZx5xN8sE0=",
    "BCRYPT_ROUNDS": "4",  # fast hashing in tests
    "RATE_LIMIT_ENABLED": "false",
    "SMTP_ENABLED": "false",
    "UPLOAD_DIR": str(_TMP / "uploads"),
    "MODEL_DIR": str(_TMP / "models"),
    "LLM_PROVIDER": "disabled",
})

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.permissions import Role  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Employee, User  # noqa: E402
from app.services.permissions import invalidate_cache  # noqa: E402
from scripts.seed import seed_reference  # noqa: E402

PASSWORD = "Str0ng!Passw0rd"


@pytest.fixture(scope="session", autouse=True)
def _schema():
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean_db():
    """Empty every table and re-seed reference data before each test."""
    with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())
    invalidate_cache()
    with SessionLocal() as db:
        seed_reference(db)
        db.commit()
    yield


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture(scope="session")
def _sample_copy(_schema, tmp_path_factory):
    """Everything `python run.py` puts in a new database, made once and copied for each test that needs it."""
    import sqlite3

    from scripts import seed

    if engine.dialect.name != "sqlite":
        pytest.skip("the sample-data tests copy a SQLite database")
    with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())
    invalidate_cache()
    with SessionLocal() as db:
        seed.seed_reference(db)
        for step in seed.DEMO_STEPS:
            step(db)
        db.commit()
    folder = tmp_path_factory.mktemp("sample")
    copy = sqlite3.connect(folder / "sample.db", check_same_thread=False)
    raw = engine.raw_connection()
    raw.driver_connection.backup(copy)
    raw.close()
    shutil.copytree(settings.upload_dir, folder / "files")
    yield copy, folder / "files"
    copy.close()


@pytest.fixture
def sample(_sample_copy, _clean_db):
    """A session on a database that holds the full sample data."""
    engine.dispose()
    copy, files = _sample_copy
    raw = engine.raw_connection()
    copy.backup(raw.driver_connection)
    raw.close()
    for f in files.rglob("*"):  # another test may have deleted some
        target = settings.upload_dir / f.relative_to(files)
        if f.is_file() and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
    invalidate_cache()
    with SessionLocal() as session:
        yield session


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


_counter = {"n": 0}


def make_employee(db, *, manager: Employee | None = None, **fields) -> Employee:
    from datetime import date

    _counter["n"] += 1
    n = _counter["n"]
    emp = Employee(
        employee_code=fields.pop("employee_code", f"T{n:04d}"),
        first_name=fields.pop("first_name", f"Test{n}"),
        last_name=fields.pop("last_name", "User"),
        email=fields.pop("email", f"emp{n}@example.com"),
        joining_date=fields.pop("joining_date", date(2022, 1, 1)),
        manager_id=manager.id if manager else None,
        **fields,
    )
    db.add(emp)
    db.commit()
    return emp


def make_user(db, role: Role, *, email: str | None = None, employee: Employee | None = None,
              password: str = PASSWORD) -> User:
    _counter["n"] += 1
    user = User(
        email=email or f"{role.value}{_counter['n']}@example.com",
        full_name=f"{role.value.title()} User",
        role=role.value,
        hashed_password=hash_password(password),
        employee_id=employee.id if employee else None,
    )
    db.add(user)
    db.commit()
    return user


def login(client: TestClient, email: str, password: str = PASSWORD) -> dict[str, str]:
    """Sign in and return Authorization headers."""
    res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


@pytest.fixture
def auth_as(client, db):
    """auth_as(Role.HR) -> (user, headers)."""

    def _auth(role: Role, employee: Employee | None = None):
        user = make_user(db, role, employee=employee)
        return user, login(client, user.email)

    return _auth


def get_user(db, email: str) -> User:
    return db.scalar(select(User).where(User.email == email))
