"""
Utilization (4.6, 5.4): billable vs bench from the billability periods in Workforce planning.

Utilization % = billable days / (billable + bench days). Non-billable time (internal roles) is shown but not counted.
Days are calendar days inside the employee's employment; an open period runs until today. Bench time without a project is
attributed to the employee's project on that day.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import Role
from app.models.analytics import AnalyticsAlert
from app.models.employee import Project
from app.models.workforce import BillableStatus
from app.services import notifications
from app.services.analytics import data as D
from app.services.analytics import settings as cfg

STATUSES = ("billable", "bench", "non_billable")


def periods(db: Session, emps, today: date) -> list[dict]:
    """Billability periods of the employees in `emps`, cut to their employment and to today."""
    out = []
    people = {int(i): (None if _missing(left) else left.date(), department) for i, left, department in zip(emps.index, emps["left"], emps["department"])}
    for b in db.execute(select(BillableStatus.employee_id, BillableStatus.status, BillableStatus.project_id, BillableStatus.start_date,
                               BillableStatus.end_date).order_by(BillableStatus.employee_id, BillableStatus.start_date)):
        if b.employee_id not in people:
            continue
        left, department = people[b.employee_id]
        end = min(b.end_date or today, today)
        if left is not None:
            end = min(end, left)
        if end >= b.start_date:
            out.append({"employee_id": b.employee_id, "status": b.status, "project_id": b.project_id, "start": b.start_date, "end": end,
                        "open": b.end_date is None and left is None, "department": department})
    return out


def _missing(v) -> bool:
    import pandas as pd

    return pd.isna(v)


def overlap(start: date, end: date, lo: date, hi: date) -> int:
    return max(0, (min(end, hi) - max(start, lo)).days + 1)


def rates(d: dict) -> dict:
    base = d["billable"] + d["bench"]
    return {**{s: d[s] for s in STATUSES}, "billable_pct": D.pct(d["billable"], base), "bench_pct": D.pct(d["bench"], base)}


def _zero() -> dict:
    return {s: 0 for s in STATUSES}


def summarise(rows: list[dict], months: list[tuple[date, date]], project_on, names: dict[int, str]) -> dict:
    """Person-days by month, department and project for the given (start, end) month buckets."""
    trend, by_dept, by_proj = [], defaultdict(_zero), defaultdict(_zero)
    dept_month: dict[tuple[str, int], dict] = defaultdict(_zero)
    people: dict[str, set] = defaultdict(set)
    proj_people: dict[str, set] = defaultdict(set)
    for i, (lo, hi) in enumerate(months):
        total = _zero()
        for r in rows:
            n = overlap(r["start"], r["end"], lo, hi)
            if not n:
                continue
            total[r["status"]] += n
            by_dept[r["department"]][r["status"]] += n
            dept_month[(r["department"], i)][r["status"]] += n
            people[r["department"]].add(r["employee_id"])
            if r["status"] != "non_billable":
                pid = r["project_id"] or project_on(r["employee_id"], min(r["end"], hi))
                name = names.get(pid, "No project")
                by_proj[name][r["status"]] += n
                proj_people[name].add(r["employee_id"])
        trend.append({"month": D.month_start(lo), "label": D.label(lo), **rates(total)})
    departments = [{"name": k, "people": len(people[k]), **rates(v), "trend": [rates(dept_month[(k, i)])["billable_pct"] for i in range(len(months))]}
                   for k, v in by_dept.items()]
    projects = [{"name": k, "people": len(proj_people[k]), **rates(v)} for k, v in by_proj.items()]
    total = _zero()
    for t in trend:
        for s in STATUSES:
            total[s] += t[s]
    return {"trend": trend, "total": rates(total),
            "departments": sorted(departments, key=lambda r: (r["billable_pct"] is None, r["billable_pct"] or 0)),
            "projects": sorted(projects, key=lambda r: -(r["billable"] + r["bench"]))}


def alert_month(f: D.Filters, today: date) -> date | None:
    """The last complete month inside the range."""
    m = D.month_start(min(f.end, today))
    if D.month_end(m) > min(f.end, today):
        m = D.add_months(m, -1)
    return m if D.month_end(m) >= f.start and m >= D.month_start(f.start) else None


def alerts(result: dict, bench: list[dict], months: list[tuple[date, date]], month: date | None, settings: dict) -> list[dict]:
    """Low utilization and sharp drops per department for the last complete month, and people on the bench for too long."""
    low, drop = settings["low_percent"], settings["drop_points"]
    out = []
    index = next((i for i, (lo, _) in enumerate(months) if month and D.month_start(lo) == month), None)
    if index is not None:
        for d in result["departments"]:
            now = d["trend"][index]
            before = [v for v in d["trend"][max(0, index - 3):index] if v is not None]
            if now is None:
                continue
            if now < low:
                out.append({"kind": "low", "severity": "danger" if now < low - 20 else "warning", "key": f"low:{d['name']}", "title": f"{d['name']}: {now:g}% billable",
                            "text": f"Below the {low:g}% target in {D.label(month)} ({d['people']} people)."})
            elif before and sum(before) / len(before) - now >= drop:
                out.append({"kind": "drop", "severity": "warning", "key": f"drop:{d['name']}", "title": f"{d['name']}: down to {now:g}%",
                            "text": f"{sum(before) / len(before) - now:.1f} points below the average of the previous {len(before)} months."})
    for b in bench:
        if b["days"] >= settings["bench_days"]:
            out.append({"kind": "bench", "severity": "danger" if b["days"] >= 2 * settings["bench_days"] else "warning", "key": f"bench:{b['id']}",
                        "title": f"{b['name']}: {b['days']} days on the bench", "text": f"{b['department']} · since {b['since']:%d %b %Y}", "employee_id": b["id"]})
    return sorted(out, key=lambda a: (a["severity"] != "danger", a["kind"], a["title"]))


def compute(db: Session, f: D.Filters, today: date | None = None, emps=None) -> dict:
    today = today or date.today()
    settings = cfg.get(db)["utilization"]
    emps = D.employees(db, f) if emps is None else emps
    rows = periods(db, emps, today)
    projects = D.lookup_names(db, Project)
    history = D.ProjectHistory(db, {int(i): (None if _missing(p) else int(p)) for i, p in zip(emps["id"], emps["project_id"])})
    months = [f.bucket(m) for m in f.months]
    result = summarise(rows, months, history.on, projects)
    active = emps[D.on_rolls(emps, today)]
    who = {int(i): (code, name) for i, code, name in zip(active.index, active["code"], active["name"])}
    current = [r for r in rows if r["open"] and r["start"] <= today and r["employee_id"] in who]
    bench = sorted(({"id": r["employee_id"], "code": who[r["employee_id"]][0], "name": who[r["employee_id"]][1], "department": r["department"],
                     "project": projects.get(history.on(r["employee_id"], today)), "since": r["start"], "days": (today - r["start"]).days + 1}
                    for r in current if r["status"] == "bench"), key=lambda b: -b["days"])
    now = {s: sum(1 for r in current if r["status"] == s) for s in STATUSES}
    month = alert_month(f, today)
    return {**result, "now": {**now, "not_tracked": len(active) - sum(now.values()), "people": len(active)}, "bench": bench,
            "avg_bench_days": round(sum(b["days"] for b in bench) / len(bench)) if bench else 0,
            "alerts": alerts(result, bench, months, month, settings), "alert_month": D.label(month) if month else None, "settings": settings}


def last_month_rate(db: Session, f: D.Filters, emps, today: date | None = None) -> dict:
    """Utilization of the last complete month and its change - for KPI cards."""
    today = today or date.today()
    m = D.add_months(D.month_start(today), -1)
    rows = periods(db, emps, today)
    out = []
    for lo in (m, D.add_months(m, -1)):
        t = _zero()
        for r in rows:
            t[r["status"]] += overlap(r["start"], r["end"], lo, D.month_end(lo))
        out.append(rates(t)["billable_pct"])
    return {"month": D.label(m), "percent": out[0], "change": round(out[0] - out[1], 1) if None not in out else None}


def send_alerts(db: Session, today: date | None = None) -> int:
    """Daily job: tell HR and Admin about new low-utilization alerts, once per alert and month."""
    today = today or date.today()
    f = D.make_filters(D.add_months(today, -5), today, None, None, None, today)
    found = compute(db, f, today)["alerts"]
    period = today.strftime("%Y-%m")
    seen = set(db.scalars(select(AnalyticsAlert.key).where(AnalyticsAlert.kind == "utilization", AnalyticsAlert.period == period)))
    new = [a for a in found if a["key"][:60] not in seen]
    for a in new:
        person = a["kind"] == "bench"  # no names in the stored record
        db.add(AnalyticsAlert(kind="utilization", key=a["key"][:60], period=period, title="Long bench time" if person else a["title"][:200], body="" if person else a["text"]))
    if new:
        head = ", ".join(a["title"] for a in new[:3]) + (f" and {len(new) - 3} more" if len(new) > 3 else "")
        for role in (Role.HR, Role.ADMIN):
            notifications.notify_role(db, role.value, f"Low utilization: {len(new)} new alert{'s' if len(new) > 1 else ''}", head,
                                      link="/analytics/utilization", category="warning", email=False)
    db.flush()
    return len(new)
