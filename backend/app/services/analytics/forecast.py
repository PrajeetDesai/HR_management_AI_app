"""
Headcount and hiring forecast (4.3) with Holt-Winters exponential smoothing (statsmodels).

History    complete months since the first recorded exit or payroll month, whichever is earlier (people who left before that are not
           in the system, so older headcount would look like steady growth). At most 36 months.
Method     level only, damped trend, linear trend, or damped trend with a 12-month season (36+ months); the one with the smallest
           error on the last months, which are held back for this test, is refitted on everything.
Hiring     hires needed in a month = forecast growth + expected exits. Expected exits are the smoothed monthly exits, or the people
           already serving notice if that is more.
"""
from __future__ import annotations

import logging
import math
import warnings
from collections import Counter
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.recruitment import Application, Job, JobStatus, Stage
from app.models.workforce import HeadcountPlan
from app.services.analytics import data as D
from app.services.analytics import people

logger = logging.getLogger(__name__)

MAX_MONTHS = 36
Z80 = 1.2816  # 80% interval
METHODS = [("Level", {"trend": None, "damped": False, "season": False}), ("Damped trend", {"trend": "add", "damped": True, "season": False}),
           ("Linear trend", {"trend": "add", "damped": False, "season": False}), ("Damped trend and season", {"trend": "add", "damped": True, "season": True})]
MIN_OBS = {"Level": 6, "Damped trend": 10, "Linear trend": 8, "Damped trend and season": 30}


# =========================================================================================
# Holt-Winters
# =========================================================================================
def _fit(values: list[float], spec: dict):
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
    import numpy as np

    with warnings.catch_warnings(), np.errstate(divide="ignore", invalid="ignore"):
        warnings.simplefilter("ignore")  # convergence notes on short or constant series
        return ExponentialSmoothing(np.asarray(values, dtype=float), trend=spec["trend"], damped_trend=spec["damped"], seasonal="add" if spec["season"] else None,
                                    seasonal_periods=12 if spec["season"] else None, initialization_method="estimated").fit()


def _forecast(result, steps: int) -> list[float]:
    import numpy as np

    with np.errstate(divide="ignore", invalid="ignore"):  # AIC of a perfect fit
        return [float(v) for v in result.forecast(steps)]


def _finite(xs) -> bool:
    return all(math.isfinite(float(x)) for x in xs)


def holdout(n: int) -> int:
    return max(3, min(6, n // 4))


def fit_series(values: list[float], methods=METHODS) -> dict:
    """Pick the method with the smallest error on held-back months, then refit on all values."""
    n, k = len(values), holdout(len(values))
    best = None
    for name, spec in methods:
        if n - k < MIN_OBS[name]:
            continue
        try:
            predicted = _forecast(_fit(values[:-k], spec), k)
        except Exception as exc:  # noqa: BLE001 - a method that can't be fitted is simply not used
            logger.info("Forecast method %s not used: %s", name, exc)
            continue
        if not _finite(predicted):
            continue
        error = sum(abs(a - p) for a, p in zip(values[-k:], predicted)) / k
        if best is None or error < best["mae"] - 1e-9:
            best = {"name": name, "spec": spec, "mae": float(error)}
    if best is None:
        best = {"name": "Level", "spec": METHODS[0][1], "mae": None}
    result = _fit(values, best["spec"])
    p = result.params
    level = abs(sum(values[-k:]) / k)
    used = 2 + (2 if best["spec"]["trend"] else 0) + (1 if best["spec"]["damped"] else 0) + (13 if best["spec"]["season"] else 0)
    sse = float(sum((a - b) ** 2 for a, b in zip(values, result.fittedvalues)))

    def param(name: str, default: float) -> float:
        v = p.get(name)
        v = default if v is None else float(v)
        return v if math.isfinite(v) else default

    return {"result": result, "method": best["name"], "holdout": k, "mae": None if best["mae"] is None else round(best["mae"], 3),
            "mape": None if best["mae"] is None or not level else round(best["mae"] / level, 4), "sigma": math.sqrt(sse / max(1, n - used)),
            "alpha": param("smoothing_level", 0.0), "beta": param("smoothing_trend", 0.0) if best["spec"]["trend"] else 0.0,
            "phi": param("damping_trend", 1.0) if best["spec"]["damped"] else 1.0, "gamma": param("smoothing_seasonal", 0.0) if best["spec"]["season"] else 0.0}


def predict(fit: dict, steps: int) -> list[dict]:
    """[{value, low, high}] - an 80% interval from the standard variance formula of additive exponential smoothing."""
    values = _forecast(fit["result"], steps)
    out, total, phi_sum = [], 1.0, 0.0
    for h, v in enumerate(values, start=1):
        half = Z80 * fit["sigma"] * math.sqrt(total)
        out.append({"value": max(0.0, v), "low": max(0.0, v - half), "high": max(0.0, v + half)})
        phi_sum += fit["phi"] ** h
        c = fit["alpha"] * (1 + fit["beta"] * phi_sum) + (fit["gamma"] * (1 - fit["alpha"]) if fit["gamma"] and h % 12 == 0 else 0.0)
        total += c * c
    return out


# =========================================================================================
# Series
# =========================================================================================
def history_months(db: Session, emps, today: date) -> list[date]:
    """Complete months that can be trusted (see the module docstring)."""
    last = D.add_months(D.month_start(today), -1)
    known = [D.month_start(d.date()) for d in emps["left"].dropna()] + D.run_months(db)[:1]
    start = min(known) if known else (D.month_start(emps["joined"].min().date()) if len(emps) else last)
    start = max(start, D.add_months(last, -(MAX_MONTHS - 1)))
    return D.months_between(start, last) if start <= last else []


def series(emps, months: list[date]) -> dict:
    if not months:
        return {"headcount": [], "joined": [], "exits": []}
    f = D.Filters(months[0], D.month_end(months[-1]))
    rows = people.monthly(emps, f, {})
    return {"headcount": [float(r["closing"]) for r in rows], "joined": [r["joined"] for r in rows], "exits": [float(r["exits"]) for r in rows]}


def scope_fit(emps, months: list[date]) -> dict:
    s = series(emps, months)
    return {"months": [m.isoformat() for m in months], **s, "headcount_fit": fit_series(s["headcount"]), "exits_fit": fit_series(s["exits"], METHODS[:1])}


def requirements(db: Session, config: dict, today: date | None = None) -> dict:
    today = today or date.today()
    months = history_months(db, D.employees(db), today)
    have = len(months)
    need = int(config["min_months"])
    return {"ok": have >= need, "need": [{"label": "complete months of headcount history", "have": have, "need": need}]}


def train(db: Session, config: dict, today: date | None = None) -> dict:
    today = today or date.today()
    emps = D.employees(db)
    months = history_months(db, emps, today)
    scopes = {"all": scope_fit(emps, months)}
    for column, prefix in (("department_id", "dept"), ("site_id", "site")):
        for key, part in emps[emps[column].notna()].groupby(column):
            if int(D.on_rolls(part, D.month_end(months[-1])).sum()) >= 3:
                scopes[f"{prefix}:{int(key)}"] = scope_fit(part, months)
    main = scopes["all"]["headcount_fit"]
    return {"payload": {"scopes": scopes}, "rows_used": len(months) * len(scopes), "accuracy": None if main["mape"] is None else round(max(0.0, 1 - main["mape"]), 4),
            "metric": f"Headcount accuracy on the last {main['holdout']} months",
            "metrics": {"method": main["method"], "mae": main["mae"], "mape": main["mape"], "holdout_months": main["holdout"], "months": len(months), "series": len(scopes),
                        "exits_mae": scopes["all"]["exits_fit"]["mae"]},
            "params": {"interval": "80%", "max_months": MAX_MONTHS}, "features": ["monthly headcount", "monthly exits"],
            "data_from": months[0], "data_to": D.month_end(months[-1])}


# =========================================================================================
# Forecast for the screen
# =========================================================================================
def _scope_key(f: D.Filters) -> str | None:
    if f.ids is not None or (f.department_id is not None and f.site_id is not None):
        return None
    if f.department_id is not None:
        return f"dept:{f.department_id}"
    return f"site:{f.site_id}" if f.site_id is not None else "all"


def scope_for(payload: dict | None, key: str | None, emps, months: list[date]) -> tuple[dict, bool]:
    """(fitted scope, from the saved model?). Refits when the saved model is older than the data."""
    saved = (payload or {}).get("scopes", {}).get(key) if key else None
    if saved and saved["months"] == [m.isoformat() for m in months]:
        now = series(emps, months)
        if saved["headcount"] == now["headcount"] and saved["exits"] == now["exits"]:
            return saved, True
    return scope_fit(emps, months), False


def hiring_plan(start: float, headcount: list[float], exits: list[float]) -> list[int]:
    """Whole hires per month for a forecast headcount path and expected exits (rounded so the total stays right, never negative)."""
    out, need, done, before = [], 0.0, 0, start
    for h, x in zip(headcount, exits):
        need += (h - before) + x
        before = h
        target = max(done, math.floor(need + 0.5))
        out.append(target - done)
        done = target
    return out


def open_positions(db: Session) -> dict[int, int]:
    """Open requisitions per department: openings minus people who already joined."""
    joined = dict(db.execute(select(Application.job_id, func.count()).where(Application.stage == Stage.JOINED).group_by(Application.job_id)).all())
    out: Counter = Counter()
    for jid, dept, openings in db.execute(select(Job.id, Job.department_id, Job.openings).where(Job.status == JobStatus.OPEN)):
        if dept is not None:
            out[dept] += max(0, openings - joined.get(jid, 0))
    return dict(out)


def department_needs(db: Session, emps, months: list[date], payload: dict | None, steps: int, today: date, whole_company: bool) -> list[dict]:
    plans = dict(db.execute(select(HeadcountPlan.department_id, HeadcountPlan.planned).where(HeadcountPlan.year == today.year, HeadcountPlan.project_id.is_(None))).all())
    open_by_dept = open_positions(db) if whole_company else {}
    out = []
    for key, part in emps[emps["department_id"].notna()].groupby("department_id"):
        key = int(key)
        current = int(D.on_rolls(part, today).sum())
        plan = plans.get(key) if whole_company else None
        if not current and not plan:
            continue
        known = sum(n for m, n in people.upcoming_exits(part, today).items() if m < D.add_months(today, steps))
        if whole_company and payload and f"dept:{key}" in payload["scopes"]:
            scope, _ = scope_for(payload, f"dept:{key}", part, months)
            exits = sum(p["value"] for p in predict(scope["exits_fit"], steps))
            future = predict(scope["headcount_fit"], steps)[-1]["value"]
        else:  # too small for its own forecast: last year's exit rate, stable headcount
            year = series(part, months[-12:])
            exits = sum(year["exits"]) / max(1, len(year["exits"])) * steps
            future = float(current)
        exits = max(exits, known)
        trend = max(0, math.floor(future - current + exits + 0.5))
        for_plan = max(0, math.floor(plan - (current - exits) + 0.5)) if plan is not None else None
        positions = open_by_dept.get(key, 0)
        needed = trend if for_plan is None else for_plan
        out.append({"id": key, "name": part["department"].iloc[0], "current": current, "plan": plan, "forecast": round(future, 1), "expected_exits": round(exits, 1),
                    "known_exits": known, "hires_trend": trend, "hires_plan": for_plan, "open_positions": positions, "to_open": max(0, needed - positions)})
    return sorted(out, key=lambda r: (-(r["hires_plan"] if r["hires_plan"] is not None else r["hires_trend"]), r["name"]))


def compute(db: Session, f: D.Filters, steps: int, payload: dict | None, min_months: int, today: date | None = None) -> dict:
    today = today or date.today()
    everyone = D.employees(db)
    emps = D.employees(db, f) if f.narrowed else everyone
    months = history_months(db, everyone, today)
    current = int(D.on_rolls(emps, today).sum())
    base = {"current": current, "steps": steps, "need": [{"label": "complete months of headcount history", "have": len(months), "need": min_months}]}
    if len(months) < min_months:
        return {**base, "status": "not_enough_data"}
    if current < 3:
        return {**base, "status": "too_small"}
    scope, saved = scope_for(payload, _scope_key(f), emps, months)
    head = predict(scope["headcount_fit"], steps)
    exits = predict(scope["exits_fit"], steps)
    known = people.upcoming_exits(emps, today)
    future = [D.add_months(months[-1], k) for k in range(1, steps + 1)]
    expected = [max(x["value"], float(known.get(m, 0))) for m, x in zip(future, exits)]
    hires = hiring_plan(scope["headcount"][-1], [h["value"] for h in head], expected)
    rows = [{"label": D.label(m), "headcount": round(h["value"], 1), "low": round(h["low"], 1), "high": round(h["high"], 1), "exits": round(x, 1),
             "known_exits": known.get(m, 0), "hires": n} for m, h, x, n in zip(future, head, expected, hires)]
    replacement = min(sum(hires), math.floor(sum(expected) + 0.5))
    fit = scope["headcount_fit"]
    departments = department_needs(db, emps, months, payload, steps, today, f.ids is None and f.site_id is None)
    planned = [d["hires_plan"] for d in departments if d["hires_plan"] is not None]
    return {**base, "status": "ok", "saved_model": saved, "method": fit["method"], "holdout_months": fit["holdout"], "mape": fit["mape"], "mae": fit["mae"],
            "history": [{"label": D.label(m), "headcount": int(h), "joined": j, "exits": int(x)} for m, h, j, x in
                        zip(months, scope["headcount"], scope["joined"], scope["exits"])],
            "forecast": rows, "departments": departments,
            "summary": {"current": current, "end": rows[-1]["headcount"], "end_low": rows[-1]["low"], "end_high": rows[-1]["high"], "end_label": rows[-1]["label"],
                        "hires": sum(hires), "replacement": replacement, "growth": sum(hires) - replacement, "hires_plan": sum(planned) if planned else None, "plan_year": today.year, "expected_exits": round(sum(expected), 1),
                        "known_exits": sum(known.get(m, 0) for m in future)}}
