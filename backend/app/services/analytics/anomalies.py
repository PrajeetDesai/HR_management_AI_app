"""
Payroll cost anomalies: Isolation Forest on payslips (employee x month) and on department costs (department x month).

A row is reported when the forest marks it as an outlier AND at least one measurable difference explains it, so a clean month gives
no false list of "the strangest 3%". An extreme difference (such as double pay) is always reported, also when the history has nothing
to compare it with (a forest can't split on a value that never varied). Accuracy is the share of deliberately wrong test payslips found.
"""
from __future__ import annotations

import math
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.payroll import PayrollRun, Payslip
from app.services.analytics import data as D

SLIP_FEATURES = ["pay_ratio", "overtime_share", "reimbursement_share", "lop_share", "deduction_shift"]
DEPT_FEATURES = ["cost_ratio", "per_head_ratio", "people_ratio", "overtime_share", "reimbursement_share"]
WINDOW = 6  # "usual" = median of up to six earlier months


def _usual(df, key: str, col: str, min_periods: int = 2):
    """The median of the earlier rows of the same key (rows are in month order)."""
    earlier = df.groupby(key, sort=False)[col].shift(1)
    return earlier.groupby(df[key], sort=False).rolling(WINDOW, min_periods=min_periods).median().reset_index(level=0, drop=True).reindex(df.index)


def slip_frame(slips):
    """Features per payslip. `usual` columns come from the employee's own earlier months."""
    import numpy as np

    df = slips.sort_values(["employee_id", "month"], ignore_index=True).copy()
    df["daily"] = np.where(df["paid_days"] > 0, df["gross"] / df["paid_days"].where(df["paid_days"] > 0), np.nan)
    df["usual_daily"] = _usual(df, "employee_id", "daily")
    df["deduction_rate"] = np.where(df["gross"] > 0, df["deductions"] / df["gross"].where(df["gross"] > 0), np.nan)
    df["usual_deduction"] = _usual(df, "employee_id", "deduction_rate")
    return add_features(df)


def add_features(df):
    import numpy as np

    gross = df["gross"].where(df["gross"] > 0)
    df["pay_ratio"] = np.log((df["daily"] / df["usual_daily"]).clip(lower=0.01)).fillna(0.0)
    df["overtime_share"] = (df["overtime"] / gross).fillna(0.0)
    df["usual_month"] = (df["usual_daily"] * df["days_in_month"]).fillna(df["gross"]).clip(lower=1.0)  # a normal month, so part months don't look odd
    df["reimbursement_share"] = df["reimbursements"] / df["usual_month"]
    df["lop_share"] = df["lop_days"] / df["days_in_month"]
    df["deduction_shift"] = (df["deduction_rate"] - df["usual_deduction"]).fillna(0.0)
    return df


def dept_frame(slips, departments: dict[int, str]):
    """Features per department and month, against the department's own earlier months."""
    import numpy as np

    df = slips.copy()
    df["department"] = [departments.get(int(e), "Unassigned") for e in df["employee_id"]]
    g = df.groupby(["department", "month"], as_index=False).agg(cost=("cost", "sum"), people=("employee_id", "count"), gross=("gross", "sum"),
                                                                overtime=("overtime", "sum"), reimbursements=("reimbursements", "sum"))
    g = g.sort_values(["department", "month"], ignore_index=True)
    g["per_head"] = g["cost"] / g["people"]
    for col in ("cost", "per_head", "people"):
        g[f"usual_{col}"] = _usual(g, "department", col, 3)
        g[f"{col}_ratio"] = np.log((g[col] / g[f"usual_{col}"]).clip(lower=0.01))
    g["overtime_share"] = (g["overtime"] / g["gross"].where(g["gross"] > 0)).fillna(0.0)
    g["reimbursement_share"] = (g["reimbursements"] / (g["gross"] + g["reimbursements"]).where(g["gross"] > 0)).fillna(0.0)
    return g


def _percent(ratio: float) -> str:
    return f"{abs(math.exp(ratio) - 1) * 100:.0f}% {'above' if ratio > 0 else 'below'}"


def slip_reasons(r) -> list[str]:
    """Differences worth reporting. Small amounts (below 10% of a normal month's pay, 2% for deductions) are ignored."""
    out = []
    normal = r["usual_month"]
    if abs(math.exp(r["pay_ratio"]) - 1) >= 0.15 and abs(r["gross"] - r["usual_daily"] * r["paid_days"]) >= 0.10 * normal:
        out.append(f"Pay per day is {_percent(r['pay_ratio'])} the usual")
    if r["overtime_share"] >= 0.10:
        out.append(f"Overtime is {r['overtime_share'] * 100:.0f}% of gross pay")
    if r["reimbursement_share"] >= 0.15:
        out.append(f"Reimbursements are {r['reimbursement_share'] * 100:.0f}% of a normal month's pay")
    if r["lop_days"] >= 5:
        out.append(f"{r['lop_days']:g} days without pay")
    if abs(r["deduction_shift"]) >= 0.04 and abs(r["deduction_shift"]) * r["gross"] >= 0.02 * normal:
        out.append(f"Deductions are {abs(r['deduction_shift']) * 100:.0f} points {'higher' if r['deduction_shift'] > 0 else 'lower'} than usual")
    return out


def extreme(df):
    """Mask: so far from normal that it is reported whatever the forest says."""
    import numpy as np

    material = df["usual_daily"].notna() & ((df["gross"] - df["usual_daily"] * df["paid_days"]).abs() >= 0.10 * df["usual_month"])
    ratio = np.exp(df["pay_ratio"])
    return (material & ((ratio >= 1.5) | (ratio <= 0.6))) | (df["overtime_share"] >= 0.25) | (df["reimbursement_share"] >= 0.40)


def suspects(model, df):
    """Rows that the forest marks or that are extreme, with their score (low = strange)."""
    if not len(df):
        return df.assign(score=[])
    out = df.assign(score=model.decision_function(df[SLIP_FEATURES].to_numpy()))
    return out[(out["score"] < 0) | extreme(out)]


def dept_reasons(r) -> list[str]:
    out = []
    if abs(math.exp(r["cost_ratio"]) - 1) >= 0.15:
        out.append(f"Cost is {_percent(r['cost_ratio'])} the usual")
    if abs(math.exp(r["per_head_ratio"]) - 1) >= 0.12:
        out.append(f"Cost per employee is {_percent(r['per_head_ratio'])} the usual")
    if r["overtime_share"] >= 0.08:
        out.append(f"Overtime is {r['overtime_share'] * 100:.0f}% of gross pay")
    if r["reimbursement_share"] >= 0.08:
        out.append(f"Reimbursements are {r['reimbursement_share'] * 100:.0f}% of the payout")
    return out


def requirements(db: Session, cfg: dict, today: date | None = None) -> dict:
    rows = db.scalar(select(func.count(Payslip.id)).join(PayrollRun, Payslip.run_id == PayrollRun.id).where(PayrollRun.status.in_(D.FINAL_RUNS))) or 0
    need = [("payslips in reviewed or locked payroll runs", rows, int(cfg["min_rows"])), ("payroll months", len(D.run_months(db)), int(cfg["min_months"]))]
    return {"ok": all(have >= want for _, have, want in need), "need": [{"label": a, "have": b, "need": c} for a, b, c in need]}


def _forest(x, percent: float):
    from sklearn.ensemble import IsolationForest

    return IsolationForest(n_estimators=200, contamination=min(0.5, percent / 100), random_state=42, n_jobs=1).fit(x.to_numpy())


def flag_slips(model, df) -> list[bool]:
    found = suspects(model, df)
    explained = {i for i, r in zip(found.index, found.to_dict("records")) if slip_reasons(r)}
    return [i in explained for i in df.index]


def _test_errors(model, df) -> dict:
    """Detection test: make copies of normal payslips wrong in four ways, from slightly to badly, and see how many are reported."""
    import numpy as np

    rng = np.random.default_rng(7)
    base = df[df["usual_daily"].notna() & (df["paid_days"] >= 10)]
    sample = base.sample(min(len(base), 120), random_state=7).copy()
    if sample.empty:
        return {"tested": 0, "found": None, "false_alarms": None}
    false_alarms = sum(flag_slips(model, sample)) / len(sample)
    wrong = sample.copy().reset_index(drop=True)
    for i in range(len(wrong)):
        kind = i % 4
        if kind == 0:  # paid too much
            wrong.loc[i, "gross"] *= rng.uniform(1.2, 2.0)
        elif kind == 1:  # overtime entered wrongly
            extra = wrong.loc[i, "gross"] * rng.uniform(0.15, 0.5)
            wrong.loc[i, "overtime"] += extra
            wrong.loc[i, "gross"] += extra
        elif kind == 2:  # reimbursement with an extra digit
            wrong.loc[i, "reimbursements"] += wrong.loc[i, "gross"] * rng.uniform(0.2, 1.0)
        else:  # paid too little
            wrong.loc[i, "gross"] *= rng.uniform(0.3, 0.8)
    wrong["daily"] = wrong["gross"] / wrong["paid_days"]
    wrong["deduction_rate"] = wrong["deductions"] / wrong["gross"]
    found = flag_slips(model, add_features(wrong))
    return {"tested": len(wrong), "found": round(sum(found) / len(found), 3), "false_alarms": round(false_alarms, 3)}


def train(db: Session, cfg: dict, today: date | None = None) -> dict:
    """Returns {payload, rows_used, accuracy, metric, metrics, params, features, data_from, data_to}."""
    import numpy as np

    slips = D.payslips(db)
    emps = D.employees(db)
    sf = slip_frame(slips)
    percent = float(cfg["flag_percent"])
    slip_model = _forest(sf[SLIP_FEATURES], percent)
    df = dept_frame(slips, dict(zip(emps["id"], emps["department"]))).replace([np.inf, -np.inf], np.nan).dropna(subset=DEPT_FEATURES)
    dept_model = _forest(df[DEPT_FEATURES], max(percent, 5.0)) if len(df) >= 30 else None
    test = _test_errors(slip_model, sf)
    flagged = sum(flag_slips(slip_model, sf))
    return {"payload": {"slip": slip_model, "dept": dept_model}, "rows_used": len(sf), "accuracy": test["found"], "metric": "Test errors found",
            "metrics": {"test_errors": test, "flagged_payslips": flagged, "department_rows": len(df)}, "params": {"flag_percent": percent, "trees": 200, "window_months": WINDOW},
            "features": SLIP_FEATURES + [f"department_{c}" for c in DEPT_FEATURES], "data_from": slips["month"].min().date(), "data_to": slips["month"].max().date()}


_found_cache: dict[str, tuple[tuple, list[dict]]] = {}


def unusual_payslips(db: Session, model, version: str | None) -> list[dict]:
    """Every payslip worth reporting, compared with the same person's earlier ones. Kept until a payslip or the model changes."""
    import pandas as pd

    slips, key = D.all_payslips(db)
    key = (version, *key)
    cached = _found_cache.get(key[1]) if version else None
    if cached is not None and cached[0] == key:
        return cached[1]
    out = []
    for r in suspects(model, slip_frame(slips)).to_dict("records") if len(slips) else []:
        reasons = slip_reasons(r)
        if reasons:
            month = r["month"].date()
            expected = None if pd.isna(r["usual_daily"]) else float(r["usual_daily"] * r["paid_days"])
            out.append({"employee_id": int(r["employee_id"]), "month": month, "label": D.label(month), "gross": round(float(r["gross"])),
                        "expected": round(expected) if expected is not None else None, "cost": round(float(r["cost"])), "reasons": reasons,
                        "severity": round(float(-r["score"]), 4)})
    if version:
        _found_cache[key[1]] = (key, out)
    return out


def detect(db: Session, payload: dict, f: D.Filters, emps, version: str | None = None) -> dict:
    """Anomalies inside the date range for the employees in scope. version: checksum of the saved model (allows results to be kept)."""
    import numpy as np
    import pandas as pd

    first, last = D.month_start(f.start), D.month_start(f.end)
    lo = pd.Timestamp(first)
    info = emps[["code", "name", "department"]].to_dict("index")
    people = [{**info[r["employee_id"]], **r} for r in unusual_payslips(db, payload["slip"], version)
              if r["employee_id"] in info and first <= r["month"] <= last]
    slips = D.payslips(db, emps.index, None, f.end) if payload.get("dept") is not None else []
    depts = []
    if len(slips):
        df = dept_frame(slips, dict(zip(emps["id"], emps["department"]))).replace([np.inf, -np.inf], np.nan).dropna(subset=DEPT_FEATURES)
        df = df[df["month"] >= lo]
        if len(df):
            score = payload["dept"].decision_function(df[DEPT_FEATURES].to_numpy())
            for (_, r), s in zip(df.iterrows(), score):
                reasons = dept_reasons(r) if s < 0 else []
                if reasons:
                    depts.append({"department": r["department"], "month": r["month"].date(), "label": D.label(r["month"].date()), "cost": round(float(r["cost"])),
                                  "expected": round(float(r["usual_cost"])), "people": int(r["people"]), "reasons": reasons, "severity": round(float(-s), 4)})
    key = lambda a: (a["month"], a["severity"])  # noqa: E731
    return {"payslips": sorted(people, key=key, reverse=True), "departments": sorted(depts, key=key, reverse=True)}
