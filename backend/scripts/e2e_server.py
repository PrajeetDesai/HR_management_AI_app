"""
Start the API against a fresh, seeded SQLite database - used by Playwright.

    python -m scripts.e2e_server            # http://localhost:8000

Never use this for real data: it deletes and recreates `.e2e.db` on every start.
Secrets are generated per run if not provided.
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

# One DB file per port, so two test servers never fight over the same file.
DB_FILE = Path(__file__).resolve().parents[1] / f".e2e-{os.environ.get('E2E_API_PORT', '8000')}.db"

os.environ.update({
    "ENVIRONMENT": "test",
    "DATABASE_URL": f"sqlite:///{DB_FILE.as_posix()}",
    "RATE_LIMIT_ENABLED": "false",  # tests sign in many times
    "SMTP_ENABLED": "false",
    "LLM_PROVIDER": "disabled",
    "BCRYPT_ROUNDS": "4",
    "UPLOAD_DIR": str(DB_FILE.parent / ".e2e-uploads"),
    "MODEL_DIR": str(DB_FILE.parent / ".e2e-models"),
})
os.environ.setdefault("JWT_SECRET_KEY", secrets.token_urlsafe(48))
if not os.environ.get("FIELD_ENCRYPTION_KEYS"):
    from cryptography.fernet import Fernet

    os.environ["FIELD_ENCRYPTION_KEYS"] = Fernet.generate_key().decode()


def _add_leaver(db) -> None:
    """leaver@example.com exists only for the exit tests, so no shared demo user leaves the company."""
    from datetime import date

    from sqlalchemy import select

    from app.core.security import hash_password
    from app.models import Designation, Employee, User
    from scripts.seed import DEMO_PASSWORD, _salary

    boss = db.scalar(select(Employee).where(Employee.email == "manager@example.com"))
    emp = Employee(employee_code="EMP8001", first_name="Leela", last_name="Menon", email="leaver@example.com", joining_date=date(2017, 4, 3),
                   department_id=boss.department_id, designation_id=db.scalar(select(Designation.id).where(Designation.code == "SE")),
                   manager_id=boss.id, salary_structure=_salary(1_200_000))
    db.add(emp)
    db.flush()
    db.add(User(email=emp.email, full_name=emp.full_name, role="employee", hashed_password=hash_password(DEMO_PASSWORD), employee_id=emp.id))
    db.flush()


def main() -> None:
    DB_FILE.unlink(missing_ok=True)
    import uvicorn

    from app.db.base import Base
    from app.db.session import SessionLocal, engine
    import app.models  # noqa: F401
    from scripts.seed import seed_analytics_demo, seed_demo, seed_exit_demo, seed_onboarding_demo, seed_payroll_demo, seed_recruitment_demo, seed_reference, seed_relations_demo

    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed_reference(db)
        seed_demo(db, 50)
        seed_recruitment_demo(db)
        seed_onboarding_demo(db)
        seed_payroll_demo(db)
        seed_relations_demo(db)
        seed_exit_demo(db)
        seed_analytics_demo(db)
        _add_leaver(db)
        db.commit()
        # The app trains missing models at start-up, but not in the test environment.
        from app.services.analytics import registry

        registry.train_all(db, trigger="auto")
        db.commit()
    uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.environ.get("E2E_API_PORT", "8000")), log_level="warning")


if __name__ == "__main__":
    main()
