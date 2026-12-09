"""Filters, month helpers and pandas frames loaded from the other modules' tables."""
from __future__ import annotations

import calendar
import math
import threading
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.employee import Department, Designation, Employee, EmployeeStatus, Project, Site
from app.models.exits import ExitCase, ExitStatus
from app.models.misc import ConsentRecord
from app.models.payroll import PayrollRun, Payslip, RunStatus
from app.models.workforce import EmployeeMovement

MAX_MONTHS = 60
FINAL_RUNS = (RunStatus.REVIEWED, RunStatus.LOCKED)  # draft payroll is never analysed


# ---- Dates ---------------------------------------------------------------------------
def month_start(d: date) -> date:
    return d.replace(day=1)


@lru_cache(maxsize=4096)
def month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def add_months(d: date, n: int) -> date:
    """First day of the month n months away."""
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, 1)


def months_between(start: date, end: date) -> list[date]:
    out, m = [], month_start(start)
    while m <= end:
        out.append(m)
        m = add_months(m, 1)
    return out


def label(m: date) -> str:
    return m.strftime("%b %y")


# ---- Numbers (JSON-safe) ---------------------------------------------------------------
def num(v, digits: int = 2) -> float | None:
    """A rounded float; None for missing values."""
    if v is None:
        return None
    f = float(v)
    return None if math.isnan(f) or math.isinf(f) else round(f, digits)


def pct(part: float, whole: float, digits: int = 1) -> float | None:
    return round(float(part) / float(whole) * 100, digits) if whole else None


def change(new: float | None, old: float | None) -> float | None:
    """Percentage change; None when there is nothing to compare with."""
    return round((float(new) - float(old)) / abs(float(old)) * 100, 1) if new is not None and old else None


def days(delta: timedelta) -> float:
    return delta.total_seconds() / 86400


def as_date(v) -> date | None:
    return v.date() if isinstance(v, datetime) else v


# ---- Filters ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Filters:
    start: date
    end: date
    department_id: int | None = None
    site_id: int | None = None
    ids: frozenset[int] | None = None  # row-level scope (managers: their reporting line); None = everyone

    @property
    def months(self) -> list[date]:
        return months_between(self.start, self.end)

    @property
    def narrowed(self) -> bool:
        return self.department_id is not None or self.site_id is not None or self.ids is not None

    def bucket(self, m: date) -> tuple[date, date]:
        """The part of a month inside the date range."""
        return max(m, self.start), min(month_end(m), self.end)


def make_filters(start: date | None, end: date | None, department_id: int | None, site_id: int | None, ids: set[int] | None,
                 today: date | None = None) -> Filters:
    """Default range: the last 12 months including the current one. Future dates are cut to today."""
    today = today or date.today()
    end = min(end or today, today)
    start = start or add_months(end, -11)
    if start > end:
        raise AppError("The start date must be before the end date.", code="bad_range")
    if len(months_between(start, end)) > MAX_MONTHS:
        raise AppError(f"Choose a range of at most {MAX_MONTHS} months.", code="bad_range")
    return Filters(start, end, department_id, site_id, None if ids is None else frozenset(ids))


# ---- Employees ---------------------------------------------------------------------------
_EMP_COLS = ["id", "code", "first", "last", "department_id", "department", "designation_id", "designation", "site_id", "site", "project_id", "project",
             "manager_id", "joined", "exit_date", "status", "anonymized"]


def employees(db: Session, f: Filters | None = None):
    """One row per employee in scope, indexed by id. `left` is set only for people who have exited; people serving notice are
    still on the rolls. Filters use each employee's current department and site."""
    import pandas as pd

    stmt = (select(Employee.id, Employee.employee_code, Employee.first_name, Employee.last_name, Employee.department_id, Department.name,
                   Employee.designation_id, Designation.name, Employee.site_id, Site.name, Employee.project_id, Project.name, Employee.manager_id,
                   Employee.joining_date, Employee.exit_date, Employee.status, Employee.anonymized)
            .outerjoin(Department, Employee.department_id == Department.id).outerjoin(Designation, Employee.designation_id == Designation.id)
            .outerjoin(Site, Employee.site_id == Site.id).outerjoin(Project, Employee.project_id == Project.id).order_by(Employee.id))
    if f is not None:
        if f.ids is not None:
            stmt = stmt.where(Employee.id.in_(f.ids or {-1}))
        if f.department_id is not None:
            stmt = stmt.where(Employee.department_id == f.department_id)
        if f.site_id is not None:
            stmt = stmt.where(Employee.site_id == f.site_id)
    df = pd.DataFrame([tuple(r) for r in db.execute(stmt)], columns=_EMP_COLS)
    exited = df["status"] == EmployeeStatus.EXITED
    df = df[~(exited & df["exit_date"].isna())].copy()  # exited without a date: can't be placed in time
    df["name"] = [f"{a} {b}".strip() for a, b in zip(df["first"], df["last"])]
    for c in ("department", "designation", "site", "project"):
        df[c] = df[c].astype(object).where(df[c].notna(), "Unassigned")
    df["joined"] = pd.to_datetime(df["joined"])
    df["exit_date"] = pd.to_datetime(df["exit_date"])
    df["left"] = df["exit_date"].where(df["status"] == EmployeeStatus.EXITED)
    df.index = pd.Index([int(i) for i in df["id"]], name="employee_id")
    return df


def on_rolls(df, day: date):
    """Mask: employed at the end of `day`."""
    import pandas as pd

    t = pd.Timestamp(day)
    return (df["joined"] <= t) & (df["left"].isna() | (df["left"] > t))


def lookup_names(db: Session, model) -> dict[int, str]:
    return dict(db.execute(select(model.id, model.name)).all())


def voluntary_exits(db: Session) -> dict[int, date]:
    """employee id -> the day they resigned (pending resignations count from the day they were submitted)."""
    return dict(db.execute(select(ExitCase.employee_id, ExitCase.resignation_date).where(
        ExitCase.kind == "resignation", ExitCase.status.in_((ExitStatus.PENDING, ExitStatus.NOTICE, ExitStatus.COMPLETED)))
        .order_by(ExitCase.resignation_date)).all())


def other_exits(db: Session) -> dict[int, date]:
    """Terminations, retirements, ends of contract and deaths: employee id -> last working day."""
    return dict(db.execute(select(ExitCase.employee_id, ExitCase.last_working_day).where(
        ExitCase.kind != "resignation", ExitCase.status.in_((ExitStatus.NOTICE, ExitStatus.COMPLETED))).order_by(ExitCase.last_working_day)).all())


def refused_analytics(db: Session) -> set[int]:
    """Employees whose latest 'analytics' consent is a refusal: left out of individual predictions and of training."""
    latest: dict[int, bool] = {}
    for emp, granted in db.execute(select(ConsentRecord.employee_id, ConsentRecord.granted).where(ConsentRecord.purpose == "analytics")
                                   .order_by(ConsentRecord.recorded_at, ConsentRecord.id)):
        latest[emp] = granted
    return {e for e, granted in latest.items() if not granted}


class ProjectHistory:
    """Project on a given day from the movement history; the current project when there were no moves."""

    def __init__(self, db: Session, current: dict[int, int | None]):
        self.current = current
        self.moves: dict[int, list[tuple[date, int | None, int | None]]] = defaultdict(list)
        for e, day, frm, to in db.execute(select(EmployeeMovement.employee_id, EmployeeMovement.effective_date, EmployeeMovement.from_project_id,
                                                 EmployeeMovement.to_project_id).order_by(EmployeeMovement.effective_date, EmployeeMovement.id)):
            self.moves[e].append((day, frm, to))

    def on(self, employee_id: int, day: date) -> int | None:
        moves = self.moves.get(employee_id)
        if not moves:
            return self.current.get(employee_id)
        i = bisect_right([m[0] for m in moves], day)
        return moves[0][1] if i == 0 else moves[i - 1][2]


# ---- Payroll ---------------------------------------------------------------------------
FIXED = ("basic", "hra", "special_allowance", "other_allowances")
_PAY_COLS = ["employee_id", "month", "days_in_month", "paid_days", "lop_days", "gross", "net", "fixed", "overtime", "reimbursements", "deductions",
             "employer_pf", "employer_other", "employer_esic", "ot_hours", "held"]


# Decrypting a year of payslips for thousands of people takes seconds, so each run's figures are kept in memory
# (never on disk) until one of its payslips changes. The table of all of them is kept as well.
_run_cache: dict[tuple[str, int], tuple[tuple, list[tuple]]] = {}
_frame_cache: dict[str, tuple[tuple, object]] = {}
_run_lock = threading.Lock()


def all_payslips(db: Session):
    """(every payslip in reviewed or locked runs, a key that changes with them). Don't change the table: it is shared."""
    import pandas as pd

    where = str(db.get_bind().engine.url)
    runs = [tuple(r) for r in db.execute(
        select(PayrollRun.id, PayrollRun.year, PayrollRun.month, func.count(Payslip.id), func.max(Payslip.updated_at))
        .join(Payslip, Payslip.run_id == PayrollRun.id).where(PayrollRun.status.in_(FINAL_RUNS))
        .group_by(PayrollRun.id, PayrollRun.year, PayrollRun.month).order_by(PayrollRun.year, PayrollRun.month))]
    key = (where, *runs)
    with _run_lock:
        cached = _frame_cache.get(where)
    if cached is not None and cached[0] == key:
        return cached[1], key
    df = pd.DataFrame(_run_rows(db, where, runs), columns=_PAY_COLS)
    for c in _PAY_COLS[2:-1]:
        df[c] = df[c].astype(float)
    df["employer"] = df["employer_pf"] + df["employer_other"] + df["employer_esic"]
    df["cost"] = df["gross"] + df["reimbursements"] + df["employer"]
    df["month"] = pd.to_datetime(df["month"])
    df = df.sort_values(["employee_id", "month"], ignore_index=True)
    with _run_lock:
        _frame_cache[where] = (key, df)
    return df, key


def _run_rows(db: Session, where: str, runs: list[tuple]) -> list[tuple]:
    """Payslip figures of the given runs [(id, year, month, payslips, last change)] as _PAY_COLS tuples."""
    out: list[tuple] = []
    for run_id, y, m, *stamp in runs:
        with _run_lock:
            cached = _run_cache.get((where, run_id))
        if cached is None or cached[0] != (y, m, *stamp):
            month, rows = date(y, m, 1), []
            for e, dim, paid, lop, a in db.execute(select(Payslip.employee_id, Payslip.days_in_month, Payslip.paid_days, Payslip.lop_days, Payslip.amounts)
                                                   .where(Payslip.run_id == run_id)):
                a = a or {}
                earn, ded, er, st = (a.get(k) or {} for k in ("earnings", "deductions", "employer", "statutory"))
                rows.append((e, month, dim, paid, lop, a.get("gross") or 0, a.get("net_pay") or 0, sum(earn.get(k) or 0 for k in FIXED),
                             earn.get("overtime") or 0, earn.get("reimbursements") or 0, sum(v or 0 for v in ded.values()),
                             (er.get("eps") or 0) + (er.get("epf_diff") or 0), (er.get("edli") or 0) + (er.get("pf_admin") or 0), er.get("esic") or 0,
                             st.get("ot_hours") or 0.0, bool(st.get("held_for_fnf"))))
            cached = ((y, m, *stamp), rows)
            with _run_lock:
                _run_cache[(where, run_id)] = cached
        out.extend(cached[1])
    return out


def payslips(db: Session, ids=None, start: date | None = None, end: date | None = None):
    """One row per payslip in reviewed or locked runs. `ids`: iterable of employee ids (None = all)."""
    import pandas as pd

    df = all_payslips(db)[0]
    keep = pd.Series(True, index=df.index)
    if start is not None:
        keep &= df["month"] >= pd.Timestamp(month_start(start))
    if end is not None:
        keep &= df["month"] <= pd.Timestamp(month_start(end))
    if ids is not None:
        keep &= df["employee_id"].isin(list(ids))
    return df[keep].reset_index(drop=True)


def run_months(db: Session, statuses=FINAL_RUNS) -> list[date]:
    return sorted(date(y, m, 1) for y, m in db.execute(select(PayrollRun.year, PayrollRun.month).where(PayrollRun.status.in_(statuses))))
