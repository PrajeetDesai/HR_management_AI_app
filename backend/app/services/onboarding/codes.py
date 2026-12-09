"""
Employee code generation (2.3): prefix + year + sequence, e.g. EMP-2026-0001.

The format is set in Settings -> Employee codes (stored in `app_settings`).
The sequence is the highest number already used for that prefix and year, plus
one, so it restarts each year and never reuses a code. The unique constraint on
employees.employee_code is the final guard against two people saving at once.
"""
from __future__ import annotations

import re
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.employee import Employee
from app.services import app_settings

KEY = "employee_code_format"
YEAR_FORMATS = ("YYYY", "YY", "none")
SEPARATORS = ("", "-", "/")


def code_head(fmt: dict, year: int) -> str:
    """Everything before the sequence number, e.g. 'EMP-2026-'."""
    sep = fmt.get("separator", "")
    parts = [fmt["prefix"]]
    if fmt.get("year", "YYYY") == "YYYY":
        parts.append(f"{year:04d}")
    elif fmt.get("year") == "YY":
        parts.append(f"{year % 100:02d}")
    return sep.join(parts) + sep


def format_code(fmt: dict, year: int, number: int) -> str:
    return code_head(fmt, year) + str(number).zfill(int(fmt.get("digits", 4)))


def next_code(db: Session, *, year: int | None = None, fmt: dict | None = None) -> str:
    fmt = fmt or app_settings.get(db, KEY)
    year = year or date.today().year
    head = code_head(fmt, year)
    pattern = re.compile(re.escape(head) + r"(\d+)$")
    used = db.scalars(select(Employee.employee_code).where(Employee.employee_code.like(f"{head}%"))).all()
    highest = max((int(m.group(1)) for code in used if (m := pattern.match(code))), default=0)
    number = highest + 1
    code = format_code(fmt, year, number)
    while db.scalar(select(Employee.id).where(Employee.employee_code == code)):  # defensive: odd legacy codes
        number += 1
        code = format_code(fmt, year, number)
    return code


def validate_format(fmt: dict) -> dict:
    prefix = str(fmt.get("prefix", "")).strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{1,10}", prefix):
        raise ValueError("Prefix must be 1-10 letters or digits")
    if fmt.get("separator", "") not in SEPARATORS:
        raise ValueError("Separator must be '-', '/' or none")
    if fmt.get("year", "YYYY") not in YEAR_FORMATS:
        raise ValueError("Year must be YYYY, YY or none")
    digits = int(fmt.get("digits", 4))
    if not 3 <= digits <= 6:
        raise ValueError("Sequence length must be 3 to 6 digits")
    return {"prefix": prefix, "separator": fmt.get("separator", ""), "year": fmt.get("year", "YYYY"), "digits": digits}
