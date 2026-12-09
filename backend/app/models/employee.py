"""Employee master data and its lookup tables."""
from __future__ import annotations

from datetime import date
from enum import StrEnum

from sqlalchemy import Date, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.encryption import EncryptedJSON, EncryptedString
from app.db.base import Base, TimestampMixin


class EmployeeStatus(StrEnum):
    ACTIVE = "active"
    NOTICE = "notice"
    EXITED = "exited"


class _Lookup(TimestampMixin):
    """Shared shape for simple lookup tables."""

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    code: Mapped[str | None] = mapped_column(String(30), unique=True)


class Department(_Lookup, Base):
    __tablename__ = "departments"


class Designation(_Lookup, Base):
    __tablename__ = "designations"


class Site(_Lookup, Base):
    __tablename__ = "sites"
    city: Mapped[str | None] = mapped_column(String(80))
    state: Mapped[str | None] = mapped_column(String(80))


class Project(_Lookup, Base):
    __tablename__ = "projects"
    client: Mapped[str | None] = mapped_column(String(120))


class Employee(TimestampMixin, Base):
    __tablename__ = "employees"
    __table_args__ = (Index("ix_employees_name", "first_name", "last_name", "id"),)  # lists and pickers sorted by name
    # Values for these columns are written to the audit log as "***changed***".
    __audit_sensitive__ = ("aadhaar_number", "pan_number", "bank_account_number", "bank_ifsc", "salary_structure")

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_code: Mapped[str] = mapped_column(String(30), unique=True, index=True)

    # Name & contact
    first_name: Mapped[str] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80), default="")
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(String(500))
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    gender: Mapped[str | None] = mapped_column(String(20))

    # Organisation
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id", ondelete="SET NULL"), index=True)
    designation_id: Mapped[int | None] = mapped_column(ForeignKey("designations.id", ondelete="SET NULL"))
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"), index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    manager_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id", ondelete="SET NULL"), index=True)

    joining_date: Mapped[date] = mapped_column(Date)
    exit_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default=EmployeeStatus.ACTIVE, index=True)

    # Sensitive - encrypted at rest, masked in the API unless VIEW_SENSITIVE.
    # Deferred: read (and decrypted) only when used, not with every list of employees.
    aadhaar_number: Mapped[str | None] = mapped_column(EncryptedString, deferred=True, deferred_group="sensitive")
    pan_number: Mapped[str | None] = mapped_column(EncryptedString, deferred=True, deferred_group="sensitive")
    bank_account_number: Mapped[str | None] = mapped_column(EncryptedString, deferred=True, deferred_group="sensitive")
    bank_ifsc: Mapped[str | None] = mapped_column(EncryptedString, deferred=True, deferred_group="sensitive")
    bank_name: Mapped[str | None] = mapped_column(String(120))
    # e.g. {"ctc_annual": 1200000, "basic": 40000, "hra": 20000, "special": 15000, "pf": 4800}
    salary_structure: Mapped[dict | None] = mapped_column(EncryptedJSON, deferred=True, deferred_group="sensitive")

    # Profile photo in the document storage, e.g. "photos/<uuid>.jpg" (see app/services/photos.py).
    photo_filename: Mapped[str | None] = mapped_column(String(80))

    # DPDP: set when personal data has been erased on request.
    anonymized: Mapped[bool] = mapped_column(default=False)

    department: Mapped[Department | None] = relationship(lazy="joined")
    designation: Mapped[Designation | None] = relationship(lazy="joined")
    site: Mapped[Site | None] = relationship(lazy="joined")
    project: Mapped[Project | None] = relationship(lazy="joined")
    manager: Mapped[Employee | None] = relationship(remote_side=[id], lazy="joined", join_depth=1)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def photo_url(self) -> str | None:
        """A short-lived signed link to the photo, for people who may see this employee."""
        from app.services.photos import url_for

        return None if self.anonymized else url_for(self.id, self.photo_filename)
