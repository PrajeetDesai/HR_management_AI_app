"""
Cost analysis (5.3) and payroll cost analysis (5.5).

Employer cost of a payslip = gross pay + reimbursements + employer PF, EDLI, admin charges and ESIC. Only reviewed and locked
payroll runs count. Full and final settlements add gratuity, leave encashment, claims and HR lines in the month of the last
working day; their salary lines count only for months without a payslip, so nothing is counted twice.
Departments are today's; projects follow the movement history.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.employee import Project
from app.models.exits import ExitCase, FnfSettlement, FnfStatus
from app.models.payroll import RunStatus
from app.services.analytics import data as D

PARTS = ("gross", "employer", "reimbursements", "exit_payments")
PART_LABELS = {"gross": "Gross pay", "employer": "Employer PF, ESIC", "reimbursements": "Reimbursements", "exit_payments": "Exit payments"}
EXIT_LINES = ("gratuity", "leave", "claims", "manual")


def exit_payments(db: Session, emps, paid: set[tuple[int, date]]) -> list[dict]:
    """Settlement amounts that payslips don't contain: [{employee_id, month, amount}]."""
    out = []
    for employee_id, last_day, amounts in db.execute(
            select(ExitCase.employee_id, ExitCase.last_working_day, FnfSettlement.amounts).join(ExitCase, FnfSettlement.exit_id == ExitCase.id)
            .where(FnfSettlement.status == FnfStatus.APPROVED)):
        if employee_id not in emps.index:
            continue
        amounts = amounts or {}
        extra = sum(line["amount"] for line in amounts.get("earnings") or [] if line.get("code") in EXIT_LINES)
        if extra:
            out.append({"employee_id": employee_id, "month": D.month_start(last_day), "amount": float(extra)})
        for m in (amounts.get("calculation") or {}).get("months", []):
            month = date(m["year"], m["month"], 1)
            if (employee_id, month) not in paid:
                out.append({"employee_id": employee_id, "month": month, "amount": float(m["gross"])})
    return out


def frame(db: Session, f: D.Filters, emps):
    """One row per employee and month in the range: the cost parts, department and project."""
    import pandas as pd

    slips = D.payslips(db, emps.index, D.month_start(f.start), f.end)
    paid = set(zip(slips["employee_id"].tolist(), slips["month"].dt.date))
    df = slips[["employee_id", "month", "gross", "employer", "reimbursements", "overtime"]].copy()
    df["people"] = 1
    df["exit_payments"] = 0.0
    lo, hi = D.month_start(f.start), f.end
    extra = [x for x in exit_payments(db, emps, paid) if lo <= x["month"] <= hi]
    if extra:
        add = pd.DataFrame([{"employee_id": x["employee_id"], "month": pd.Timestamp(x["month"]), "gross": 0.0, "employer": 0.0, "reimbursements": 0.0,
                             "overtime": 0.0, "people": 0, "exit_payments": x["amount"]} for x in extra])
        df = pd.concat([df, add], ignore_index=True) if len(df) else add
    final = {_ts(m) for m in D.run_months(db)}  # a month counts once its payroll is reviewed or locked
    df = df[df["month"].isin(final)].reset_index(drop=True)
    df["total"] = df[list(PARTS)].sum(axis=1) if len(df) else []
    names = D.lookup_names(db, Project)
    history = D.ProjectHistory(db, {int(i): (None if pd.isna(p) else int(p)) for i, p in zip(emps["id"], emps["project_id"])})
    df["department"] = df["employee_id"].map(emps["department"])
    codes, months = pd.factorize(df["month"])
    ends = [D.month_end(m.date()) for m in months]
    df["project"] = [names.get(history.on(e, ends[c]), "Unassigned") for e, c in zip(df["employee_id"].tolist(), codes.tolist())]
    return df


def grouped(df, key: str, grand_total: float, latest) -> list[dict]:
    """Totals per department or project. Change = latest payroll month against the month before."""
    out = []
    for name, g in df.groupby(key):
        monthly = g.groupby("month")["total"].sum()
        now = float(monthly.get(latest, 0.0)) if latest is not None else None
        before = [float(v) for m, v in monthly.items() if latest is not None and m < latest]
        people_months = int(g["people"].sum())
        total = float(g["total"].sum())
        out.append({"name": str(name), "total": round(total), "share": D.pct(total, grand_total), "people": int(g.loc[g["month"] == latest, "people"].sum()),
                    "per_head": round(total / people_months) if people_months else None, "latest": round(now) if now is not None else None,
                    "change": D.change(now, before[-1]) if before else None})
    return sorted(out, key=lambda r: -r["total"])


def by_employee(df, emps) -> list[dict]:
    """Cost per employee, highest first. Change = their latest month against the one before."""
    months: dict[int, list] = defaultdict(list)  # employee -> [(month, cost)] in month order
    for (e, m), v in df.groupby(["employee_id", "month"], sort=True)["total"].sum().items():
        months[e].append((m, v))
    totals = df.groupby("employee_id").agg(people=("people", "sum"), total=("total", "sum"), project=("project", "last"))
    info = emps[["code", "name", "department"]].to_dict("index")
    out = []
    for e, count, total, project in totals.itertuples():
        values = months[e]
        now, before = values[-1][1], values[-2][1] if len(values) > 1 else None
        out.append({"id": int(e), **info[e], "project": str(project), "months": int(count), "total": round(float(total)),
                    "average": round(sum(v for _, v in values) / len(values)), "latest": round(float(now)), "latest_month": D.label(values[-1][0].date()),
                    "change": D.change(now, before)})
    return sorted(out, key=lambda r: -r["total"])


def compute(db: Session, f: D.Filters, emps=None, people: bool = True) -> dict:
    """The figures of the screen. people=False leaves out the list per employee."""
    emps = D.employees(db, f) if emps is None else emps
    df = frame(db, f, emps)
    months = f.months
    draft = [D.label(m) for m in D.run_months(db, (RunStatus.DRAFT,)) if D.month_start(f.start) <= m <= f.end]
    if not len(df):
        return {"has_data": False, "draft_months": draft, "trend": [], "departments": [], "projects": [], "employees": [], "total": 0, "average": None,
                "per_head": None, "latest": None}
    by_month = df.groupby("month")[[*PARTS, "total", "people", "overtime"]].sum()
    trend, previous = [], None
    for m in months:
        ts = _ts(m)
        row = by_month.loc[ts] if ts in by_month.index else None
        item = {"month": m, "label": D.label(m), "total": round(float(row["total"])) if row is not None else None,
                **{p: (round(float(row[p])) if row is not None else None) for p in PARTS}, "people": int(row["people"]) if row is not None else 0,
                "per_head": round(float(row["total"] / row["people"])) if row is not None and row["people"] else None,
                "change": D.change(float(row["total"]), previous) if row is not None and previous else None}
        previous = float(row["total"]) if row is not None and row["people"] else previous
        trend.append(item)
    total = float(df["total"].sum())
    paid_months = [t for t in trend if t["people"]]
    latest = paid_months[-1] if paid_months else None
    latest_ts = _ts(latest["month"]) if latest else None
    employees = by_employee(df, emps) if people else []
    return {"has_data": True, "draft_months": draft, "trend": trend, "total": round(total), "average": round(total / len(paid_months)) if paid_months else None,
            "per_head": round(sum(t["total"] for t in paid_months) / sum(t["people"] for t in paid_months)) if paid_months else None,
            "latest": {"label": latest["label"], "total": latest["total"], "people": latest["people"], "per_head": latest["per_head"], "change": latest["change"]} if latest else None,
            "departments": grouped(df, "department", total, latest_ts), "projects": grouped(df, "project", total, latest_ts), "employees": employees}


def _ts(m: date):
    import pandas as pd

    return pd.Timestamp(m)
