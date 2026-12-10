"""
Attendance (3.1), roster (3.4) and biometric data (3.2).

process()    punches -> one AttendanceDay per employee per day, with flags:
             late (after shift start + grace), missing_punch (a single punch), early_exit,
             absent (working day, no punch, no leave/holiday). Extra time >= min_ot_minutes
             creates a pending OvertimeEntry for the manager (3.7).
             Punches belong to a day's shift, not to a calendar day (PunchDays): the 06:00
             punch after a 22:00-06:00 night shift belongs to the night before.
anomalies()  scikit-learn IsolationForest over per-employee monthly features
             (arrival against the shift start, its spread, late/absence/missing-punch rates, hours worked).
read_table / import_punches   CSV or Excel exports with a column mapping.
pull_from_device              optional ZKTeco pull with pyzk when ZK_DEVICE_IP is set.
"""
from __future__ import annotations

import csv
import io
import logging
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from itertools import islice

from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session, lazyload

from app.core.config import settings
from app.core.errors import AppError
from app.models.employee import Employee, EmployeeStatus
from app.models.payroll import (
    AttendanceDay, DayStatus, Holiday, LeaveRequest, OvertimeEntry, PayProfile, Punch, RequestStatus, Shift, ShiftAssignment,
)

logger = logging.getLogger(__name__)


def daterange(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def shift_minutes(shift: Shift) -> int:
    span = minutes(shift.end_time) - minutes(shift.start_time)
    return span if span > 0 else span + 24 * 60


def shift_bounds(shift: Shift, day: date) -> tuple[datetime, datetime]:
    """When the shift of `day` starts and ends; a night shift ends the next morning."""
    begins = datetime.combine(day, shift.start_time)
    return begins, begins + timedelta(minutes=shift_minutes(shift))


class PunchDays:
    """Which day's shift a punch belongs to.

    Between two shifts the cut-off is two thirds of the way from the end of one shift to the start of the next
    (people stay late more often than they come early). So the 06:02 punch after a 22:00-06:00 night shift
    belongs to the night before, and so does the 00:40 punch of someone on the 09:30-18:30 shift who stayed late.
    """

    def __init__(self, shift_of):
        self.shift_of = shift_of  # (employee_id, day) -> Shift
        self.cutoffs: dict[tuple[int, date], datetime] = {}

    def cutoff(self, emp_id: int, day: date) -> datetime:
        """Punches from this moment on belong to the next day."""
        key = (emp_id, day)
        if key not in self.cutoffs:
            ends = shift_bounds(self.shift_of(emp_id, day), day)[1]
            nxt = day + timedelta(days=1)
            begins = shift_bounds(self.shift_of(emp_id, nxt), nxt)[0]
            self.cutoffs[key] = ends + max(begins - ends, timedelta(0)) * 2 / 3
        return self.cutoffs[key]

    def __call__(self, emp_id: int, at: datetime) -> date:
        day = at.date()
        if at < self.cutoff(emp_id, day - timedelta(days=1)):
            return day - timedelta(days=1)
        if at >= self.cutoff(emp_id, day):
            return day + timedelta(days=1)
        return day


def default_shift(db: Session) -> Shift:
    shift = db.scalar(select(Shift).where(Shift.is_default.is_(True))) or db.scalar(select(Shift).order_by(Shift.id))
    if shift is None:
        raise AppError("Create a shift first (Attendance -> Roster).", code="no_shift")
    return shift


class ShiftResolver:
    """Which shift applies to an employee on a day (assignment, else the default shift)."""

    def __init__(self, db: Session, employee_ids: set[int] | None = None):
        self.default = default_shift(db)
        stmt = select(ShiftAssignment)
        if employee_ids is not None:
            stmt = stmt.where(ShiftAssignment.employee_id.in_(employee_ids or {-1}))
        shifts = {s.id: s for s in db.scalars(select(Shift))}
        self.by_emp: dict[int, list[tuple[date, date | None, Shift]]] = defaultdict(list)  # newest first
        for a in db.scalars(stmt.options(lazyload("*")).order_by(ShiftAssignment.start_date.desc())):
            self.by_emp[a.employee_id].append((a.start_date, a.end_date, shifts[a.shift_id]))

    def __call__(self, employee_id: int, day: date) -> Shift:
        for start, end, shift in self.by_emp.get(employee_id, ()):
            if start <= day and (end is None or day <= end):
                return shift
        return self.default


def holidays_between(db: Session, start: date, end: date) -> dict[date, str]:
    return {h.day: h.name for h in db.scalars(select(Holiday).where(Holiday.day >= start, Holiday.day <= end))}


def is_working_day(shift: Shift, day: date, holidays: dict) -> bool:
    return day.weekday() not in (shift.weekly_offs or []) and day not in holidays


def active_employees(db: Session, start: date, end: date, ids: set[int] | None = None, *, options=()) -> list[Employee]:
    stmt = select(Employee).options(*options).where(Employee.joining_date <= end, Employee.anonymized.is_(False))
    if ids is not None:
        stmt = stmt.where(Employee.id.in_(ids or {-1}))
    return [e for e in db.scalars(stmt.order_by(Employee.employee_code)).unique()
            if not (e.status == EmployeeStatus.EXITED and e.exit_date and e.exit_date < start)]


def evaluate_day(shift: Shift, day: date, punches: list[datetime], *, holiday: str | None, leave: LeaveRequest | None,
                 min_ot_minutes: int = 60) -> dict:
    """Pure rule for one employee-day: the punches of that day's shift (a night shift's end the next morning).
    Returns AttendanceDay fields plus `ot_minutes`."""
    out = {"shift_id": shift.id, "first_in": None, "last_out": None, "worked_minutes": 0, "late_minutes": 0, "flags": [], "ot_minutes": 0}
    working = day.weekday() not in (shift.weekly_offs or []) and not holiday
    if leave is not None and not punches:
        out["status"] = DayStatus.LEAVE
        return out
    if not punches:
        if not working:
            out["status"] = DayStatus.HOLIDAY if holiday else DayStatus.WEEKLY_OFF
        else:
            out["status"], out["flags"] = DayStatus.ABSENT, ["absent"]
        return out
    punches = sorted(punches)
    first, last = punches[0], punches[-1]
    out["first_in"] = first.time().replace(second=0, microsecond=0)
    if len(punches) == 1 or (last - first) < timedelta(minutes=2):
        out["flags"].append("missing_punch")
        out["status"] = DayStatus.PRESENT
    else:
        out["last_out"] = last.time().replace(second=0, microsecond=0)
        out["worked_minutes"] = int((last - first).total_seconds() // 60)
    if working:
        begins, ends = shift_bounds(shift, day)
        late = int((first - begins).total_seconds() // 60)
        if late > shift.grace_minutes:
            out["late_minutes"] = late
            out["flags"].append("late")
        if out["last_out"] and last < ends - timedelta(minutes=shift.grace_minutes):
            out["flags"].append("early_exit")
    if out["worked_minutes"]:
        out["status"] = DayStatus.HALF_DAY if working and out["worked_minutes"] < shift.half_day_minutes else DayStatus.PRESENT
        extra = out["worked_minutes"] - (shift_minutes(shift) if working else 0)
        if extra >= min_ot_minutes:
            out["ot_minutes"] = extra
    if leave is not None and leave.half_day:
        out["status"] = DayStatus.PRESENT  # half-day leave + worked half
    return out


DAY_FIELDS = ("shift_id", "first_in", "last_out", "worked_minutes", "late_minutes", "flags", "status")


def process(db: Session, start: date, end: date, employee_ids: set[int] | None = None) -> dict:
    """(Re)build AttendanceDay rows from punches, leave and holidays. Manually corrected days (with a note) are kept."""
    if end < start or (end - start).days > 92:
        raise AppError("Process up to 3 months at a time.", code="bad_range")
    end = min(end, date.today())
    from app.services.payroll.statutory import get as get_setting

    min_ot = get_setting(db, "payroll", end).get("min_ot_minutes", 60)
    emps = active_employees(db, start, end, employee_ids, options=(lazyload("*"),))
    ids = {e.id for e in emps}

    def of_these(column) -> list:
        return [] if employee_ids is None else [column.in_(ids or {-1})]  # everybody: no need to list them

    resolver = ShiftResolver(db, None if employee_ids is None else ids)
    holidays = holidays_between(db, start, end)
    shift_day = PunchDays(resolver)
    punches: dict[tuple[int, date], list[datetime]] = defaultdict(list)
    for emp_id, at in db.execute(select(Punch.employee_id, Punch.punched_at).where(  # a day either side: night shifts cross midnight
            *of_these(Punch.employee_id), Punch.punched_at >= datetime.combine(start - timedelta(days=1), time.min),
            Punch.punched_at <= datetime.combine(end + timedelta(days=1), time.max))):
        d = shift_day(emp_id, at)
        if start <= d <= end:
            punches[(emp_id, d)].append(at)
    leave_on: dict[tuple[int, date], LeaveRequest] = {}
    for lr in db.scalars(select(LeaveRequest).options(lazyload("*")).where(
            *of_these(LeaveRequest.employee_id), LeaveRequest.status == RequestStatus.APPROVED, LeaveRequest.start_date <= end, LeaveRequest.end_date >= start)):
        for d in daterange(max(lr.start_date, start), min(lr.end_date, end)):
            leave_on[(lr.employee_id, d)] = lr
    db.flush()
    existing = {(emp_id, day): (id_, note, dict(zip(DAY_FIELDS, values))) for emp_id, day, id_, note, *values in db.execute(
        select(AttendanceDay.employee_id, AttendanceDay.day, AttendanceDay.id, AttendanceDay.note, *(getattr(AttendanceDay, f) for f in DAY_FIELDS))
        .where(*of_these(AttendanceDay.employee_id), AttendanceDay.day >= start, AttendanceDay.day <= end))}
    ot_existing = {(o.employee_id, o.day): o for o in db.scalars(select(OvertimeEntry).options(lazyload("*")).where(
        *of_these(OvertimeEntry.employee_id), OvertimeEntry.day >= start, OvertimeEntry.day <= end))}
    counts = defaultdict(int)
    new, changed = [], []
    for emp in emps:
        last_day = min(end, emp.exit_date) if emp.exit_date else end
        for d in daterange(max(start, emp.joining_date), last_day):
            row_id, note, before = existing.get((emp.id, d), (None, None, None))
            if note:
                continue  # manual correction wins
            r = evaluate_day(resolver(emp.id, d), d, punches.get((emp.id, d), []), holiday=holidays.get(d),
                             leave=leave_on.get((emp.id, d)), min_ot_minutes=min_ot)
            ot = r.pop("ot_minutes")
            if row_id is None:
                new.append({"employee_id": emp.id, "day": d, **r})
            elif r != before:
                changed.append({"id": row_id, **r})
            counts[r["status"]] += 1
            o = ot_existing.get((emp.id, d))
            if ot and o is None:
                db.add(OvertimeEntry(employee_id=emp.id, day=d, minutes=ot, reason="Worked beyond shift hours (from attendance)"))
                counts["overtime"] += 1
            elif o is not None and o.status == RequestStatus.PENDING:
                if ot:
                    o.minutes = ot
                else:
                    db.delete(o)
    # A month of 5,000 people is 150,000 rows: they are written in bulk, and rows that stay the same are left alone.
    if new:
        db.execute(insert(AttendanceDay), new)
    if changed:
        db.execute(update(AttendanceDay), changed)
        db.expire_all()
    db.flush()
    return {"employees": len(emps), "days": sum(v for k, v in counts.items() if k != "overtime"), **counts}


# ---------------------------------------------------------------------------
# Anomaly detection (Isolation Forest)
# ---------------------------------------------------------------------------
FEATURES = [("avg_arrival", "average arrival against the shift start"), ("arrival_spread", "how much arrival time varies"),
            ("late_rate", "share of late days"), ("absence_rate", "share of absent days"),
            ("missing_punch_rate", "share of days with a missing punch"), ("avg_hours", "average hours worked")]


def arrival(first_in: time, shift_start: time) -> int:
    """Minutes after the shift start (negative: before it), so night and day shifts compare fairly."""
    return (minutes(first_in) - minutes(shift_start) + 720) % 1440 - 720


def _spread(values: list[float]) -> float:
    """Standard deviation (numpy's takes far longer for a handful of values)."""
    mean = sum(values) / len(values)
    return (sum((v - mean) ** 2 for v in values) / len(values)) ** 0.5


def anomalies(db: Session, start: date, end: date, employee_ids: set[int] | None = None) -> dict:
    import numpy as np
    from sklearn.ensemble import IsolationForest

    stmt = (select(AttendanceDay.employee_id, AttendanceDay.status, AttendanceDay.first_in, AttendanceDay.worked_minutes, AttendanceDay.flags,
                   AttendanceDay.shift_id)
            .where(AttendanceDay.day >= start, AttendanceDay.day <= end, AttendanceDay.status.in_((DayStatus.PRESENT, DayStatus.HALF_DAY, DayStatus.ABSENT))))
    if employee_ids is not None:
        stmt = stmt.where(AttendanceDay.employee_id.in_(employee_ids or {-1}))
    per_emp: dict[int, list] = defaultdict(list)
    for emp_id, *day in db.execute(stmt.order_by(AttendanceDay.employee_id)):
        per_emp[emp_id].append(day)
    starts = {s.id: s.start_time for s in db.scalars(select(Shift))}
    usual = default_shift(db).start_time if starts else time(9, 30)  # days without a shift (corrected by hand)
    rows, emps = [], []
    for emp_id, work in per_emp.items():
        if len(work) < 5:
            continue
        arrivals = [arrival(first_in, starts.get(shift_id, usual)) for _, first_in, _, _, shift_id in work if first_in] or [0]
        hours = [worked / 60 for _, first_in, worked, _, _ in work if first_in and worked] or [0]
        rows.append([sum(arrivals) / len(arrivals), _spread(arrivals), sum("late" in flags for _, _, _, flags, _ in work) / len(work),
                     sum(status == DayStatus.ABSENT for status, *_ in work) / len(work),
                     sum("missing_punch" in flags for _, _, _, flags, _ in work) / len(work), sum(hours) / len(hours)])
        emps.append(emp_id)
    if len(rows) < 8:
        return {"analysed": len(rows), "items": [], "note": "At least 8 employees with 5+ working days are needed for pattern detection."}
    X = np.array(rows)
    model = IsolationForest(n_estimators=200, contamination="auto", random_state=0).fit(X)
    scores = -model.score_samples(X)  # higher = more unusual
    preds = model.predict(X)
    med, mad = np.median(X, axis=0), np.median(np.abs(X - np.median(X, axis=0)), axis=0) + 1e-6
    people = {e.id: e for e in db.scalars(select(Employee).options(lazyload("*")).where(Employee.id.in_([e for e, p in zip(emps, preds) if p == -1] or [-1])))}
    items = []
    for i, emp_id in enumerate(emps):
        if preds[i] != -1:
            continue
        emp = people[emp_id]
        z = (X[i] - med) / (1.4826 * mad)
        reasons = []
        for j, (key, label) in enumerate(FEATURES):
            if abs(z[j]) >= 2.5:
                value = X[i][j]
                if key == "avg_arrival":
                    reasons.append(f"Arrives {'later' if z[j] > 0 else 'earlier'} than colleagues "
                                   f"(on average {abs(value):.0f} min {'after' if value >= 0 else 'before'} the shift start)")
                    continue
                shown = f"{value:.0f} min" if key == "arrival_spread" else f"{value * 100:.0f}%" if key.endswith("rate") else f"{value:.1f} h"
                reasons.append(f"{'Higher' if z[j] > 0 else 'Lower'} {label} than colleagues ({shown})")
        items.append({"employee": {"id": emp.id, "employee_code": emp.employee_code, "full_name": emp.full_name},
                      "score": round(float(scores[i]), 3), "reasons": reasons or ["Unusual combination of attendance patterns"],
                      "features": {k: round(float(X[i][j]), 2) for j, (k, _) in enumerate(FEATURES)}})
    items.sort(key=lambda x: -x["score"])
    return {"analysed": len(rows), "items": items, "note": None}


# ---------------------------------------------------------------------------
# Biometric import (CSV / Excel) and ZKTeco pull
# ---------------------------------------------------------------------------
IMPORT_EXTENSIONS = {"csv", "txt", "xlsx"}
MAX_IMPORT_ROWS = 300_000  # a month of punches for 5,000 people


def _cells(row) -> list[str]:
    return ["" if c is None else (c.isoformat(sep=" ") if isinstance(c, datetime) else str(c)) for c in row]


def read_table(filename: str, data: bytes) -> tuple[list[str], list[list[str]]]:
    ext = filename.rsplit(".", 1)[-1].lower()
    if ext not in IMPORT_EXTENSIONS:
        raise AppError("Upload a CSV or Excel (.xlsx) file.", code="bad_file")
    try:
        if ext == "xlsx":
            from openpyxl import load_workbook

            source = (_cells(r) for r in load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
                      .iter_rows(max_col=40, values_only=True))
        else:
            text = data.decode("utf-8-sig", errors="replace")
            try:
                dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
            except csv.Error:
                dialect = csv.excel
            source = csv.reader(io.StringIO(text, newline=None), dialect)
        rows = list(islice((r for r in islice(source, 1_100_000) if any(str(c).strip() for c in r)), MAX_IMPORT_ROWS + 2))
    except Exception as exc:  # noqa: BLE001 - a damaged spreadsheet raises many kinds of errors
        raise AppError("Could not read this file. Open it in Excel and save it again as .xlsx or .csv.", code="unreadable_file") from exc
    if len(rows) > MAX_IMPORT_ROWS + 1:
        raise AppError(f"The file has more than {MAX_IMPORT_ROWS:,} rows. Import it in smaller parts.", code="file_too_large")
    if len(rows) < 2:
        raise AppError("The file has no data rows.", code="empty_file")
    headers = [str(h).strip() or f"Column {i + 1}" for i, h in enumerate(rows[0])]
    return headers, [[str(c).strip() for c in r] + [""] * (len(headers) - len(r)) for r in rows[1:]]


def suggest_mapping(headers: list[str]) -> dict:
    low = [h.lower() for h in headers]

    def find(*words, exclude=()):
        for i, h in enumerate(low):
            if any(w in h for w in words) and not any(x in h for x in exclude):
                return headers[i]
        return None

    dt = find("datetime", "date time", "timestamp", "punch time", "log time", "checktime")
    return {"id_column": find("emp code", "employee code", "emp id", "employee id", "code", "user id", "userid", "enroll", "badge", "id"),
            "id_type": "biometric_id" if find("user id", "userid", "enroll", "badge", "device") else "employee_code",
            "datetime_column": dt, "date_column": None if dt else find("date"), "time_column": None if dt else find("time", exclude=("date",))}


_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
            "%Y/%m/%d %H:%M:%S", "%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d %b %Y %H:%M", "%d/%m/%Y %I:%M %p", "%d-%m-%Y %I:%M %p",
            "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %I:%M %p")


def parse_datetime(value: str) -> datetime | None:
    v = re.sub(r"\s+", " ", value.strip()).replace("T", " ") if value else ""
    v = re.sub(r"\.\d+$", "", v)
    for fmt in _FORMATS:
        try:
            return datetime.strptime(v, fmt)
        except ValueError:
            continue
    return None


def import_punches(db: Session, headers: list[str], rows: list[list[str]], mapping: dict, *, source: str = "import") -> dict:
    def col(name):
        key = mapping.get(name)
        if key and key not in headers:
            raise AppError(f"Column '{key}' is not in the file.", code="bad_mapping")
        return headers.index(key) if key else None

    id_col, dt_col, d_col, t_col = col("id_column"), col("datetime_column"), col("date_column"), col("time_column")
    if id_col is None or (dt_col is None and (d_col is None or t_col is None)):
        raise AppError("Map the employee column and either a date-time column or separate date and time columns.", code="bad_mapping")
    id_type = mapping.get("id_type", "employee_code")
    if id_type == "biometric_id":
        lookup = dict(db.execute(select(PayProfile.biometric_id, PayProfile.employee_id).where(PayProfile.biometric_id.is_not(None))).all())
    else:
        lookup = {code.upper(): i for i, code in db.execute(select(Employee.id, Employee.employee_code))}
    created, duplicates, errors, unknown = 0, 0, [], set()
    seen: set[tuple[int, datetime]] = set()
    touched: dict[int, list[date]] = defaultdict(list)
    for n, r in enumerate(rows, start=2):
        raw_id = r[id_col].strip()
        raw_id = raw_id[:-2] if raw_id.endswith(".0") else raw_id  # Excel numbers
        emp_id = lookup.get(raw_id.upper() if id_type == "employee_code" else raw_id)
        if emp_id is None:
            unknown.add(raw_id)
            continue
        stamp = parse_datetime(r[dt_col] if dt_col is not None else f"{r[d_col].split(' ')[0]} {r[t_col].split(' ')[-1]}")
        if stamp is None:
            if len(errors) < 20:
                errors.append({"row": n, "error": "Unrecognised date/time"})
            continue
        stamp = stamp.replace(second=0, microsecond=0)
        if (emp_id, stamp) in seen or db.scalar(select(Punch.id).where(Punch.employee_id == emp_id, Punch.punched_at == stamp)):
            duplicates += 1
            continue
        seen.add((emp_id, stamp))
        db.add(Punch(employee_id=emp_id, punched_at=stamp, source=source))
        touched[emp_id].append(stamp.date())
        created += 1
    db.flush()
    processed = None
    if touched:
        all_days = [d for ds in touched.values() for d in ds]
        start = min(all_days)
        end = max(all_days)
        if (end - start).days < 92:
            start -= timedelta(days=1)  # an early-morning punch can end the night shift of the day before
        if (end - start).days <= 92:
            processed = process(db, start, end, set(touched))
    return {"created": created, "duplicates": duplicates, "unknown_ids": sorted(unknown)[:50], "unknown_count": len(unknown),
            "errors": errors, "processed": processed}


def device_configured() -> bool:
    return bool(settings.zk_device_ip.strip())


def pull_from_device(db: Session) -> dict:
    """Read attendance logs from a ZKTeco device (pyzk) and import them by biometric ID."""
    if not device_configured():
        raise AppError("Set ZK_DEVICE_IP in .env to pull from a ZKTeco device.", code="no_device")
    try:
        from zk import ZK
    except ImportError as exc:
        raise AppError("The pyzk package is not installed.", code="no_pyzk") from exc
    conn = None
    try:
        conn = ZK(settings.zk_device_ip, port=settings.zk_device_port, timeout=10, password=settings.zk_device_password,
                  ommit_ping=True).connect()
        logs = conn.get_attendance() or []
    except Exception as exc:  # noqa: BLE001 - device/network errors become a friendly message
        logger.warning("ZKTeco pull failed: %s", exc, exc_info=True)
        raise AppError("Couldn't read the attendance device. Check that it is switched on and connected to the network, then try again.",
                       code="device_error") from exc
    finally:
        if conn is not None:
            try:
                conn.disconnect()
            except Exception as exc:  # noqa: BLE001 - the data has been read already
                logger.info("ZKTeco disconnect failed: %s", exc)
    since = datetime.now() - timedelta(days=45)
    rows = [[str(a.user_id), a.timestamp.strftime("%Y-%m-%d %H:%M:%S")] for a in logs if a.timestamp >= since]
    if not rows:
        return {"created": 0, "duplicates": 0, "unknown_ids": [], "unknown_count": 0, "errors": [], "processed": None}
    return import_punches(db, ["user_id", "timestamp"], rows, {"id_column": "user_id", "id_type": "biometric_id",
                                                               "datetime_column": "timestamp"}, source="device")
