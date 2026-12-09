"""The analytics dashboard: KPIs and chart series for one set of filters, and the attrition screen's data."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, defer, lazyload

from app.models.analytics import AttritionScore
from app.models.exits import ExitCase, ExitInterview, ExitStatus
from app.models.user import User
from app.services.analytics import anomalies, attrition, costs, forecast, people, registry, turnaround, utilization
from app.services.analytics import data as D
from app.services.analytics import settings as cfg


@dataclass(frozen=True)
class Access:
    """What the signed-in user may see (decided by the API layer)."""

    costs: bool  # salary-based figures: needs `employees` -> `view_sensitive`
    attrition: bool  # HR and Admin only


def scores(db: Session, emps, today: date | None = None) -> list[AttritionScore]:
    """Stored scores of the people in `emps` who may still be scored today (someone who resigned or refused consent disappears at once)."""
    allowed = set(attrition.to_score(db, emps, today or date.today()))
    stmt = select(AttritionScore).options(lazyload(AttritionScore.employee), defer(AttritionScore.factors))
    return [s for s in db.scalars(stmt.order_by(AttritionScore.score.desc(), AttritionScore.employee_id)) if s.employee_id in allowed]


def score_values(db: Session, emps, today: date | None = None) -> list:
    """Rows with employee_id and score only, of the same people as scores(): enough to count the bands."""
    allowed = set(attrition.to_score(db, emps, today or date.today()))
    return [r for r in db.execute(select(AttritionScore.employee_id, AttritionScore.score)) if r.employee_id in allowed]


def band_counts(rows: list, config: dict) -> dict:
    counts = Counter(cfg.band(s.score, config) for s in rows)
    return {b: counts.get(b, 0) for b in ("high", "medium", "low")}


def kpis(db: Session, f: D.Filters, access: Access, user: User | None, emps=None, today: date | None = None, rows: list[dict] | None = None,
         cost: dict | None = None, found: list | None = None) -> dict:
    """Headline figures. Keys are missing when the user may not see them. `rows`, `cost` and `found` (scores) are passed in when already calculated."""
    today = today or date.today()
    conf = cfg.get(db)
    emps = D.employees(db, f) if emps is None else emps
    rows = people.monthly(emps, f, D.voluntary_exits(db)) if rows is None else rows
    ps = people.summary(rows, f)
    use = utilization.last_month_rate(db, f, emps, today)
    out = {"headcount": ps["headcount"], "headcount_change": D.change(ps["headcount"], ps["opening"]), "joined": ps["joined"], "exits": ps["exits"],
           "attrition_rate": ps["attrition_rate"], "resignation_rate": ps["resignation_rate"],
           "utilization": use["percent"], "utilization_change": use["change"], "utilization_month": use["month"],
           "time_to_hire": turnaround.average(db, "hiring", f, user), "time_to_hire_target": conf["targets"]["hiring"]}
    if access.costs:
        c = costs.compute(db, f, emps, people=False) if cost is None else cost
        out |= {"cost_month": (c["latest"] or {}).get("label"), "cost": (c["latest"] or {}).get("total"), "cost_change": (c["latest"] or {}).get("change"),
                "cost_per_head": (c["latest"] or {}).get("per_head")}
    if access.attrition:
        found = score_values(db, emps, today) if found is None else found
        out |= {"scored": len(found), "high_risk": band_counts(found, conf["attrition"])["high"]}
    return out


def dashboard(db: Session, f: D.Filters, access: Access, user: User | None, today: date | None = None) -> dict:
    today = today or date.today()
    conf = cfg.get(db)
    emps = D.employees(db, f)
    resigned = D.voluntary_exits(db)
    rows = people.monthly(emps, f, resigned)
    use = utilization.compute(db, f, today, emps)
    tat = turnaround.compute(db, f, conf["targets"], user)
    loaded = registry.load(db, "forecast")
    ahead = forecast.compute(db, f, 6, loaded[1] if loaded else None, int(conf["forecast"]["min_months"]), today)
    cost = costs.compute(db, f, emps, people=False) if access.costs else None
    found = score_values(db, emps, today) if access.attrition else None
    out = {"kpis": kpis(db, f, access, user, emps, today, rows, cost, found), "labels": [r["label"] for r in rows],
           "people": {"headcount": [r["closing"] for r in rows], "joined": [r["joined"] for r in rows], "exits": [r["exits"] for r in rows]},
           "departments": people.by_group(emps, f, resigned),
           "utilization": {"billable": [t["billable_pct"] for t in use["trend"]], "bench": [t["bench_pct"] for t in use["trend"]], "target": conf["utilization"]["low_percent"],
                           "alerts": use["alerts"][:5], "alert_count": len(use["alerts"])},
           "turnaround": [{k: p[k] for k in ("key", "label", "average", "target", "within_target", "closed", "overdue")} for p in tat["processes"]],
           "forecast": {"status": ahead["status"], "need": ahead["need"], **({k: ahead[k] for k in ("history", "forecast", "summary")} if ahead["status"] == "ok" else {})}}
    if cost:
        out["costs"] = {"total": [t["total"] for t in cost["trend"]], "per_head": [t["per_head"] for t in cost["trend"]], "has_data": cost["has_data"],
                        "draft_months": cost["draft_months"]}
    if access.attrition:
        out["attrition"] = {**band_counts(found, conf["attrition"]), "scored": len(found)}
    return out


def exit_reasons(db: Session, emps, f: D.Filters) -> list[dict]:
    """Main reasons from exit interviews of people whose last day is in the range (HR and Admin only)."""
    from app.services.exits import REASONS

    stmt = (select(ExitInterview.primary_reason, ExitCase.employee_id).join(ExitCase, ExitInterview.exit_id == ExitCase.id)
            .where(ExitCase.status.in_((ExitStatus.NOTICE, ExitStatus.COMPLETED)), ExitCase.last_working_day >= f.start, ExitCase.last_working_day <= f.end))
    counts = Counter(REASONS.get(r, r) for r, e in db.execute(stmt) if e in emps.index)
    return [{"label": k, "count": n} for k, n in counts.most_common()]


def score_row(s: AttritionScore, emp, config: dict) -> dict:
    return {"id": s.employee_id, "code": emp["code"], "name": emp["name"], "department": emp["department"], "designation": emp["designation"], "site": emp["site"],
            "score": round(s.score * 100, 1), "band": cfg.band(s.score, config), "previous": round(s.previous_score * 100, 1) if s.previous_score is not None else None,
            "change": round((s.score - s.previous_score) * 100, 1) if s.previous_score is not None else None, "reasons": [r["text"] for r in s.reasons or []]}


def score_rows(emps, found: list[AttritionScore], config: dict) -> list[dict]:
    info = emps[["code", "name", "department", "designation", "site"]].to_dict("index")
    return [score_row(s, info[s.employee_id], config) for s in found]


def attrition_people(db: Session, f: D.Filters, today: date | None = None) -> list[dict]:
    """Everyone in the selection with a score, highest risk first."""
    if registry.status(db, "attrition")["state"] != "ready":
        return []
    emps = D.employees(db, f)
    return score_rows(emps, scores(db, emps, today), cfg.get(db)["attrition"])


def attrition_view(db: Session, f: D.Filters, today: date | None = None) -> dict:
    import pandas as pd

    today = today or date.today()
    conf = cfg.get(db)["attrition"]
    status = registry.status(db, "attrition")
    emps = D.employees(db, f)
    resigned = D.voluntary_exits(db)
    rows = people.monthly(emps, f, resigned)
    found = scores(db, emps, today) if status["state"] == "ready" else []
    people_rows = score_rows(emps, found, conf)
    by_dept: dict[str, Counter] = defaultdict(Counter)
    for r in people_rows:
        by_dept[r["department"]][r["band"]] += 1
    refused = D.refused_analytics(db)
    active = emps[D.on_rolls(emps, today)]
    ps = people.summary(rows, f)
    metrics = (status["model"] or {}).get("metrics") or {}
    return {"status": status, "thresholds": {"medium": conf["medium_percent"], "high": conf["high_percent"]},
            "horizon_months": ((status["model"] or {}).get("params") or {}).get("horizon_months", conf["horizon_months"]),
            "summary": {**band_counts(found, conf), "scored": len(found), "expected": round(sum(s.score for s in found), 1),
                        "on_notice": int((active["status"] == "notice").sum()), "not_scored": len([i for i in active["id"] if int(i) in refused]),
                        "too_new": int((active["joined"] > pd.Timestamp(today - timedelta(days=attrition.MIN_TENURE_DAYS))).sum()),
                        "scored_on": max((s.scored_on for s in found), default=None), "attrition_rate": ps["attrition_rate"], "resignation_rate": ps["resignation_rate"],
                        "exits": ps["exits"]},
            "employees": people_rows, "by_department": sorted(({"name": k, **{b: v.get(b, 0) for b in ("high", "medium", "low")}} for k, v in by_dept.items()),
                                                               key=lambda d: (-d["high"], -d["medium"], d["name"])),
            "trend": {"labels": [r["label"] for r in rows], "resignations": [r["resignations"] for r in rows], "other": [r["exits"] - r["resignations"] for r in rows]},
            "exit_kinds": people.exit_kinds(db, emps, f), "exit_reasons": exit_reasons(db, emps, f), "importance": metrics.get("importance", [])[:10]}


def costs_view(db: Session, f: D.Filters, people: bool = True) -> dict:
    """Cost analysis with the anomalies found by the saved model. people=False leaves out the list per employee."""
    emps = D.employees(db, f)
    out = costs.compute(db, f, emps, people)
    status = registry.status(db, "anomaly")
    loaded = registry.load(db, "anomaly")
    found = anomalies.detect(db, loaded[1], f, emps, loaded[0].sha256) if loaded else {"payslips": [], "departments": []}
    return {**out, "parts": costs.PART_LABELS, "anomaly_status": status, "anomalies": found}
