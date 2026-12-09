"""
Attrition monitoring (5.1): XGBoost risk of resigning within the next N months, with reasons.

Training   one row per employee and month-end in the past; every value is what was known on that day. The label is 1 when the
           employee resigned in the following N months. Months whose N-month outcome is not known yet are left out, and so are
           rows where someone left for another reason (termination, retirement ...) in that time.
           People in their first three months are neither scored nor used: too little is known about them.
Direction  factors with a clear meaning can only push the risk one way (a better rating never raises it): monotone constraints.
Testing    5-fold cross-validation grouped by employee (nobody is in both the training and the test part).
Reasons    XGBoost's own feature contributions (pred_contribs), in log-odds: what raises and lowers each score.
Privacy    gender, age, religion and similar data are never used. People who refused the "analytics" consent and erased people are
           left out. Scores are readable by HR and Admin only. Anonymous surveys are only used as group averages.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import case, delete, extract, func, select
from sqlalchemy.orm import Session, lazyload

from app.models.analytics import AttritionScore, RoleChange
from app.models.employee import Employee, EmployeeStatus
from app.models.payroll import AttendanceDay, DayStatus, LeaveRequest, RequestStatus
from app.models.relations import Appraisal, AppraisalCycle, IncrementProposal, Survey, SurveyResponse
from app.models.workforce import BillableStatus, Training, TrainingNomination
from app.services.analytics import data as D
from app.services.analytics import settings as cfg

NAN = float("nan")
MIN_GROUP = 3  # anonymous survey answers are only used as averages of at least this many people
MAX_HISTORY_MONTHS = 36
MIN_TENURE_DAYS = 90
MAX_EXPLAINED = 20_000  # rows used to work out how much each factor matters
FEATURES = {
    "tenure_months": "Time with the company", "pay_level": "Pay level", "pay_vs_peers": "Pay compared with the same role",
    "months_since_raise": "Time since the last pay increase", "last_raise_pct": "Size of the last pay increase", "rating": "Latest appraisal rating",
    "rating_change": "Change in rating", "absence_rate": "Absence", "late_rate": "Late arrivals", "overtime_hours": "Overtime", "leave_days": "Leave taken",
    "months_in_role": "Time in the current role", "role_changes": "Promotions and role changes", "engagement": "Engagement score",
    "bench_share": "Time on the bench", "trainings": "Trainings attended",
}
PARAMS = {"objective": "binary:logistic", "eval_metric": "logloss", "max_depth": 3, "eta": 0.05, "subsample": 0.9, "colsample_bytree": 0.8,
          "min_child_weight": 5, "lambda": 2.0, "seed": 42, "nthread": 2, "tree_method": "hist"}
ROUNDS = 150
# +1: more of it can only raise the risk, -1: can only lower it. The others are left free.
DIRECTIONS = {"pay_level": -1, "pay_vs_peers": -1, "months_since_raise": 1, "last_raise_pct": -1, "rating": -1, "rating_change": -1, "absence_rate": 1,
              "late_rate": 1, "overtime_hours": 1, "role_changes": -1, "engagement": -1, "bench_share": 1}


def _months(a: date, b: date) -> float:
    return max(0.0, (b - a).days / 30.4375)


def _key(v) -> int | None:
    """A foreign key from a DataFrame (missing values are None or NaN)."""
    return None if v is None or v != v else int(v)


def last_month_end(t: date) -> date:
    return t if t == D.month_end(t) else D.month_start(t) - timedelta(days=1)


class History:
    """Everything the features need, loaded once. `features(id, t)` uses only what was known on day t."""

    def __init__(self, db: Session):
        self.db = db
        self.emps = D.employees(db)
        self.joined = {int(i): d.date() for i, d in zip(self.emps["id"], self.emps["joined"])}
        self.designation = {int(i): _key(v) for i, v in zip(self.emps["id"], self.emps["designation_id"])}
        self.department = {int(i): _key(v) for i, v in zip(self.emps["id"], self.emps["department_id"])}
        self._load_pay(db)
        self._load_ratings(db)
        self._load_attendance(db)
        self._load_people_events(db)
        self._load_engagement(db)
        self._peer_cache: dict[date, dict] = {}
        self._group_engagement: dict[tuple[int | None, date], float] = {}

    # ---- loading --------------------------------------------------------------------
    def _load_pay(self, db: Session) -> None:
        self.pay: dict[int, list[tuple[date, float, float, float, float]]] = defaultdict(list)  # (month, fixed monthly, ot hours, lop days, days)
        slips = D.payslips(db)
        for e, m, dim, paid, lop, fixed, ot in zip(slips["employee_id"], slips["month"], slips["days_in_month"], slips["paid_days"], slips["lop_days"],
                                                   slips["fixed"], slips["ot_hours"]):
            full = fixed * dim / paid if paid >= 10 else NAN
            self.pay[int(e)].append((m.date(), full, ot, lop, dim))
        self.first_pay = slips["month"].min().date() if len(slips) else None
        self.raises: dict[int, list[tuple[date, float]]] = defaultdict(list)
        for e, rows in self.pay.items():
            before = NAN
            for m, full, *_ in rows:
                if not math.isnan(full):
                    if not math.isnan(before) and full >= before * 1.01:
                        self.raises[e].append((m, (full / before - 1) * 100))
                    before = full
        for e, at, percent in db.execute(select(IncrementProposal.employee_id, IncrementProposal.applied_at, IncrementProposal.percent)
                                         .where(IncrementProposal.status == "approved", IncrementProposal.applied_at.is_not(None))):
            self.raises[e].append((D.as_date(at), float(percent)))
        for rows in self.raises.values():
            rows.sort()
        missing = [i for i in self.joined if i not in self.pay]
        self.structure: dict[int, float] = {}  # monthly fixed pay of people without payslips
        for e, s in db.execute(select(Employee.id, Employee.salary_structure).where(Employee.id.in_(missing or [-1]))):
            if s:
                self.structure[e] = sum(float(s.get(k) or 0) for k in D.FIXED) or float(s.get("ctc_annual") or 0) / 12

    def _load_ratings(self, db: Session) -> None:
        self.ratings: dict[int, list[tuple[date, float]]] = defaultdict(list)
        for e, score, at, period_end in db.execute(select(Appraisal.employee_id, Appraisal.score, Appraisal.manager_submitted_at, AppraisalCycle.period_end)
                                                   .join(AppraisalCycle, Appraisal.cycle_id == AppraisalCycle.id)
                                                   .where(Appraisal.status == "completed", Appraisal.score.is_not(None))):
            self.ratings[e].append((D.as_date(at) or period_end, float(score)))
        for rows in self.ratings.values():
            rows.sort()

    def _load_attendance(self, db: Session) -> None:
        self.attendance: dict[int, dict[date, tuple[int, float, int]]] = defaultdict(dict)  # month -> (working days, absences, late days)
        y, m = extract("year", AttendanceDay.day), extract("month", AttendanceDay.day)
        stmt = (select(AttendanceDay.employee_id, y, m, func.count(),
                       func.sum(case((AttendanceDay.status == DayStatus.ABSENT, 1.0), (AttendanceDay.status == DayStatus.HALF_DAY, 0.5), else_=0.0)),
                       func.sum(case((AttendanceDay.late_minutes > 0, 1), else_=0)))
                .where(AttendanceDay.status.in_((DayStatus.PRESENT, DayStatus.HALF_DAY, DayStatus.ABSENT))).group_by(AttendanceDay.employee_id, y, m))
        for e, year, month, n, absent, late in db.execute(stmt):
            self.attendance[e][date(int(year), int(month), 1)] = (int(n), float(absent or 0), int(late or 0))

    def _load_people_events(self, db: Session) -> None:
        self.roles: dict[int, list[date]] = defaultdict(list)
        for e, d in db.execute(select(RoleChange.employee_id, RoleChange.effective_date).order_by(RoleChange.effective_date)):
            self.roles[e].append(d)
        self.leaves: dict[int, list[tuple[date, float]]] = defaultdict(list)
        for e, d, n in db.execute(select(LeaveRequest.employee_id, LeaveRequest.start_date, LeaveRequest.days)
                                  .where(LeaveRequest.status == RequestStatus.APPROVED).order_by(LeaveRequest.start_date)):
            self.leaves[e].append((d, float(n)))
        self.has_leave_data = bool(self.leaves)
        self.trainings: dict[int, list[date]] = defaultdict(list)
        for e, at in db.execute(select(TrainingNomination.employee_id, Training.starts_at).join(Training, TrainingNomination.training_id == Training.id)
                                .where(TrainingNomination.status == "attended").order_by(Training.starts_at)):
            self.trainings[e].append(D.as_date(at))
        self.bench: dict[int, list[tuple[str, date, date | None]]] = defaultdict(list)
        for e, s, a, b in db.execute(select(BillableStatus.employee_id, BillableStatus.status, BillableStatus.start_date, BillableStatus.end_date)
                                     .where(BillableStatus.status.in_(("billable", "bench")))):
            self.bench[e].append((s, a, b))

    def _load_engagement(self, db: Session) -> None:
        rating_ids = {s.id: [str(q.id) for q in s.questions if q.kind == "rating"] for s in db.scalars(select(Survey))}
        self.own: dict[int, list[tuple[date, float]]] = defaultdict(list)
        self.dept_answers: dict[int | None, list[tuple[date, float]]] = defaultdict(list)
        self.all_answers: list[tuple[date, float]] = []
        for sid, e, dept, answers, at in db.execute(select(SurveyResponse.survey_id, SurveyResponse.employee_id, SurveyResponse.department_id,
                                                           SurveyResponse.answers, SurveyResponse.submitted_at)):
            vals = [float(answers[q]) for q in rating_ids.get(sid, []) if isinstance((answers or {}).get(q), (int, float))]
            if not vals:
                continue
            item = (D.as_date(at), sum(vals) / len(vals))
            if e is not None:
                self.own[e].append(item)
            self.dept_answers[dept].append(item)
            self.all_answers.append(item)
        for rows in (*self.own.values(), *self.dept_answers.values(), self.all_answers):
            rows.sort()

    # ---- values on a day ---------------------------------------------------------------
    @staticmethod
    def _latest(rows: list[tuple[date, float]], t: date, back: int = 1) -> tuple[date, float] | None:
        i = bisect_right(rows, (t, math.inf)) - back
        return rows[i] if i >= 0 else None

    def monthly_pay(self, e: int, t: date) -> float:
        for m, full, *_ in reversed(self.pay.get(e, [])):
            if D.month_end(m) <= t and not math.isnan(full):
                return full
        return self.structure.get(e, NAN)

    def peers(self, t: date) -> dict:
        """Median monthly pay per designation and per department of everyone employed on day t, and all pay sorted."""
        if t in self._peer_cache:
            return self._peer_cache[t]
        import statistics

        groups: dict[tuple[str, int], list[float]] = defaultdict(list)
        everyone: list[float] = []
        active = self.emps[D.on_rolls(self.emps, t)]
        for i in active["id"]:
            e = int(i)
            v = self.monthly_pay(e, t)
            if math.isnan(v) or v <= 0:
                continue
            groups[("designation", self.designation[e])].append(v)
            groups[("department", self.department[e])].append(v)
            everyone.append(v)
        out = {k: statistics.median(v) for k, v in groups.items() if k[1] is not None and len(v) >= MIN_GROUP}
        out["all"] = sorted(everyone)
        self._peer_cache[t] = out
        return out

    def _pay_features(self, e: int, t: date, anchor: date) -> dict:
        pay = self.monthly_pay(e, t)
        peers = self.peers(t)
        median = peers.get(("designation", self.designation[e])) or peers.get(("department", self.department[e]))
        raises = self.raises.get(e, [])
        last = self._latest(raises, t)
        slips = [r for r in self.pay.get(e, []) if D.month_end(r[0]) <= anchor]
        if last:
            since = _months(last[0], t)
        elif slips and slips[0][0] > D.add_months(self.joined[e], 2):
            known = _months(slips[0][0], t)  # joined before payroll history starts: at least this long without an increase
            since = known if known >= 12 else NAN
        else:
            since = _months(self.joined[e], t)
        recent = slips[-3:]
        days = sum(r[4] for r in recent)
        everyone = peers["all"]
        level = bisect_right(everyone, pay) / len(everyone) if len(everyone) >= MIN_GROUP and not math.isnan(pay) else NAN
        return {"pay_level": level, "pay_vs_peers": pay / median if median and not math.isnan(pay) else NAN, "months_since_raise": since,
                "last_raise_pct": last[1] if last else NAN, "overtime_hours": sum(r[2] for r in recent) / len(recent) if recent else NAN,
                "absence_rate": sum(r[3] for r in recent) / days if days else NAN}

    def _attendance_features(self, e: int, anchor: date) -> dict:
        months = [self.attendance.get(e, {}).get(D.add_months(anchor, -k)) for k in range(3)]
        rows = [r for r in months if r]
        n = sum(r[0] for r in rows)
        return {"absence": sum(r[1] for r in rows) / n if n >= 10 else NAN, "late_rate": sum(r[2] for r in rows) / n if n >= 10 else NAN}

    def _engagement(self, e: int, t: date) -> float:
        """Own answers in named surveys, else the department's average, else everyone's - from the last 12 months."""
        since = t - timedelta(days=365)
        own = self._latest(self.own.get(e, []), t)
        if own and own[0] > since:
            return own[1]
        key = (self.department[e], t)
        if key not in self._group_engagement:
            self._group_engagement[key] = self._average_engagement(key[0], since, t)
        return self._group_engagement[key]

    def _average_engagement(self, department_id: int | None, since: date, t: date) -> float:
        for rows in (self.dept_answers.get(department_id, []), self.all_answers):
            vals = [v for d, v in rows if since < d <= t]
            if len(vals) >= MIN_GROUP:
                return sum(vals) / len(vals)
        return NAN

    def _bench_share(self, e: int, t: date) -> float:
        lo = t - timedelta(days=180)
        n = {"billable": 0, "bench": 0}
        for s, a, b in self.bench.get(e, []):
            end = min(b or t, t)
            n[s] += max(0, (end - max(a, lo)).days + 1)
        total = n["billable"] + n["bench"]
        return n["bench"] / total if total >= 20 else NAN

    def features(self, e: int, t: date) -> dict:
        anchor = last_month_end(t)
        joined = self.joined[e]
        pay = self._pay_features(e, t, anchor)
        att = self._attendance_features(e, anchor)
        ratings = self.ratings.get(e, [])
        now, before = self._latest(ratings, t), self._latest(ratings, t, 2)
        roles = [d for d in self.roles.get(e, []) if d <= t]
        half_year, year, two_years = t - timedelta(days=182), t - timedelta(days=365), t - timedelta(days=730)
        return {**pay, "absence_rate": att["absence"] if math.isnan(pay["absence_rate"]) else pay["absence_rate"], "late_rate": att["late_rate"],
                "tenure_months": _months(joined, t), "rating": now[1] if now else NAN, "rating_change": now[1] - before[1] if now and before else NAN,
                "leave_days": sum(n for d, n in self.leaves.get(e, []) if half_year < d <= t) if self.has_leave_data else NAN,
                "months_in_role": _months(max(roles[-1] if roles else joined, joined), t), "role_changes": float(sum(1 for d in roles if d > two_years)),
                "engagement": self._engagement(e, t), "bench_share": self._bench_share(e, t),
                "trainings": float(sum(1 for d in self.trainings.get(e, []) if year < d <= t))}

    def matrix(self, rows: list[tuple[date, int]]):
        import pandas as pd

        return pd.DataFrame([self.features(e, t) for t, e in rows], columns=list(FEATURES)).astype(float)


# =========================================================================================
# Training rows
# =========================================================================================
def exit_events(db: Session, emps) -> tuple[dict[int, date], dict[int, date]]:
    """(resignations, other exits). Exited employees without an exit record count as resignations on their exit date."""
    resigned, others = D.voluntary_exits(db), D.other_exits(db)
    for i, left in zip(emps["id"], emps["left"]):
        if left == left and int(i) not in resigned and int(i) not in others:
            resigned[int(i)] = left.date()
    return resigned, others


def design(emps, resigned: dict[int, date], others: dict[int, date], excluded: set[int], horizon: int, today: date,
           first_pay: date | None) -> list[tuple[date, int, int]]:
    """[(month-end, employee id, label)] - see the module docstring."""
    if not resigned:
        return []
    start = max(D.add_months(today, -MAX_HISTORY_MONTHS), D.add_months(min(resigned.values()), -horizon), *([first_pay] if first_pay else []))
    rows = []
    joined = {int(i): d.date() for i, d in zip(emps["id"], emps["joined"])}
    for m in D.months_between(start, today):
        t = D.month_end(m)
        end = D.month_end(D.add_months(m, horizon))
        if end > today:
            break
        active = emps[D.on_rolls(emps, t)]
        for e in active["id"]:
            e = int(e)
            if e in excluded or joined[e] > t - timedelta(days=MIN_TENURE_DAYS) or (e in resigned and resigned[e] <= t) or (e in others and others[e] <= t):
                continue
            if e in others and others[e] <= end and not (e in resigned and resigned[e] <= end):
                continue  # left for another reason: we don't know whether they would have resigned
            rows.append((t, e, int(e in resigned and t < resigned[e] <= end)))
    return rows


def excluded_ids(db: Session, emps) -> set[int]:
    return D.refused_analytics(db) | {int(i) for i, a in zip(emps["id"], emps["anonymized"]) if a}


def _design_for(db: Session, config: dict, today: date):
    emps = D.employees(db)
    resigned, others = exit_events(db, emps)
    months = D.run_months(db)
    return design(emps, resigned, others, excluded_ids(db, emps), int(config["horizon_months"]), today, months[0] if months else None)


def requirements(db: Session, config: dict, today: date | None = None) -> dict:
    rows = _design_for(db, config, today or date.today())
    leavers = len({e for _, e, y in rows if y})
    need = [("employee-months of history", len(rows), int(config["min_rows"])), ("resignations in that history", leavers, int(config["min_exits"]))]
    return {"ok": all(have >= want for _, have, want in need), "need": [{"label": a, "have": b, "need": c} for a, b, c in need]}


# =========================================================================================
# Training
# =========================================================================================
def _fit(x, y):
    import xgboost as xgb

    rules = "(" + ",".join(str(DIRECTIONS.get(c, 0)) for c in x.columns) + ")"
    return xgb.train({**PARAMS, "monotone_constraints": rules}, xgb.DMatrix(x, label=y, feature_names=list(x.columns)), ROUNDS)


def _predict(booster, x):
    import xgboost as xgb

    return booster.predict(xgb.DMatrix(x, feature_names=list(x.columns)))


def contributions(booster, x):
    """(rows x features) matrix of log-odds contributions; the last column of pred_contribs (the bias) is dropped."""
    import xgboost as xgb

    return booster.predict(xgb.DMatrix(x, feature_names=list(x.columns)), pred_contribs=True)[:, :-1]


def usable_features(x) -> list[str]:
    """Leave out features recorded for less than 30% of the rows, and those that never change."""
    return [c for c in x.columns if x[c].notna().mean() >= 0.3 and x[c].nunique(dropna=True) > 1]


def cross_validate(x, y, groups, config: dict) -> dict:
    import numpy as np
    from sklearn.metrics import average_precision_score, roc_auc_score
    from sklearn.model_selection import StratifiedGroupKFold

    folds = min(5, len({g for g, v in zip(groups, y) if v}))
    if folds < 2:
        return {"auc": None}
    oof = np.full(len(y), np.nan)
    for train, test in StratifiedGroupKFold(n_splits=folds, shuffle=True, random_state=42).split(x, y, groups):
        if len(set(y[train])) < 2:
            continue
        oof[test] = _predict(_fit(x.iloc[train], y[train]), x.iloc[test])
    ok = ~np.isnan(oof)
    if len(set(y[ok])) < 2:
        return {"auc": None}
    bands = {}
    labels = np.array([cfg.band(p, config) for p in oof[ok]])
    for b in ("high", "medium", "low"):
        mask = labels == b
        bands[b] = {"rows": int(mask.sum()), "left": round(float(y[ok][mask].mean()) * 100, 1) if mask.any() else None}
    return {"auc": round(float(roc_auc_score(y[ok], oof[ok])), 3), "average_precision": round(float(average_precision_score(y[ok], oof[ok])), 3),
            "base_rate": round(float(y[ok].mean()) * 100, 1), "bands": bands, "folds": folds}


def train(db: Session, config: dict, today: date | None = None) -> dict:
    import numpy as np

    today = today or date.today()
    rows = _design_for(db, config, today)
    history = History(db)
    x = history.matrix([(t, e) for t, e, _ in rows])
    y = np.array([label for *_, label in rows])
    groups = np.array([e for _, e, _ in rows])
    used = usable_features(x)
    x = x[used]
    scores = cross_validate(x, y, groups, config)
    booster = _fit(x, y)
    strength = np.abs(contributions(booster, x if len(x) <= MAX_EXPLAINED else x.sample(MAX_EXPLAINED, random_state=42))).mean(axis=0)
    total = float(strength.sum()) or 1.0
    importance = sorted(({"feature": f, "label": FEATURES[f], "share": round(float(s) / total * 100, 1)} for f, s in zip(used, strength)), key=lambda i: -i["share"])
    return {"payload": {"booster": booster, "features": used, "horizon_months": int(config["horizon_months"])}, "rows_used": len(rows),
            "accuracy": scores.get("auc"), "metric": "AUC (0.5 = guessing, 1 = perfect)",
            "metrics": {**scores, "importance": importance, "resignations": len({e for _, e, v in rows if v}), "positive_rows": int(y.sum()),
                        "not_used": [FEATURES[f] for f in FEATURES if f not in used]},
            "params": {**PARAMS, "rounds": ROUNDS, "directions": {f: DIRECTIONS[f] for f in used if f in DIRECTIONS}, "horizon_months": int(config["horizon_months"])}, "features": used,
            "data_from": rows[0][0], "data_to": rows[-1][0]}


# =========================================================================================
# Scoring and reasons
# =========================================================================================
def _span(months: float) -> str:
    return f"{months / 12:.1f} years" if months >= 24 else f"{months:.0f} months"


def describe(key: str, v: float) -> str:
    """A feature value in plain words. Pay amounts are never shown."""
    if v is None or math.isnan(v):
        return f"{FEATURES[key]}: not recorded"
    return {
        "tenure_months": lambda: f"{_span(v)} with the company",
        "pay_level": lambda: "Among the lowest-paid 10% of employees" if v <= 0.1 else "Among the highest-paid 10% of employees" if v > 0.9 else f"Paid more than {v * 100:.0f}% of employees",
        "pay_vs_peers": lambda: "Paid the same as others in the role" if abs(v - 1) < 0.02 else f"Paid {abs(v - 1) * 100:.0f}% {'more' if v > 1 else 'less'} than others in the role",
        "months_since_raise": lambda: f"No pay increase for {_span(v)}" if v >= 6 else f"Pay increase {v:.0f} months ago",
        "last_raise_pct": lambda: f"Last pay increase {v:.0f}%", "rating": lambda: f"Latest rating {v:.1f} of 5",
        "rating_change": lambda: "Rating unchanged" if abs(v) < 0.05 else f"Rating {'up' if v > 0 else 'down'} {abs(v):.1f}",
        "absence_rate": lambda: f"Absent or unpaid on {v * 100:.1f}% of days (3 months)", "late_rate": lambda: f"Late on {v * 100:.0f}% of days (3 months)",
        "overtime_hours": lambda: f"{v:.0f} overtime hour{'' if round(v) == 1 else 's'} a month", "leave_days": lambda: f"{v:g} leave days in 6 months",
        "months_in_role": lambda: f"{_span(v)} in the current role", "role_changes": lambda: f"{v:.0f} promotion{'' if v == 1 else 's'} or role change{'' if v == 1 else 's'} in 2 years" if v else "No promotion or role change in 2 years",
        "engagement": lambda: f"Engagement score {v:.1f} of 5", "bench_share": lambda: f"On the bench {v * 100:.0f}% of the last 6 months",
        "trainings": lambda: f"{v:.0f} training{'' if v == 1 else 's'} in 12 months" if v else "No training in 12 months",
    }[key]()


def explain(used: list[str], values, contrib) -> tuple[list[dict], list[dict]]:
    """(top reasons that raise the risk, every factor) sorted by strength. Contributions are log-odds."""
    factors = [{"key": k, "label": FEATURES[k], "text": describe(k, float(v)), "contribution": round(float(c), 3)} for k, v, c in zip(used, values, contrib)]
    factors.sort(key=lambda x: -abs(x["contribution"]))
    known = {k for k, v in zip(used, values) if not math.isnan(float(v))}
    reasons = [{"key": x["key"], "text": x["text"], "contribution": x["contribution"]} for x in factors if x["contribution"] >= 0.1 and x["key"] in known][:3]
    return reasons, factors


def to_score(db: Session, emps, today: date) -> list[int]:
    """Active employees past their first three months who have not resigned; people who refused analytics consent and erased people are left out."""
    resigned, others = exit_events(db, emps)
    skip = excluded_ids(db, emps) | set(resigned) | {e for e, d in others.items() if d >= today}
    active = emps[D.on_rolls(emps, today) & (emps["status"] == EmployeeStatus.ACTIVE)]
    since = today - timedelta(days=MIN_TENURE_DAYS)
    return [int(i) for i, joined in zip(active["id"], active["joined"]) if int(i) not in skip and joined.date() <= since]


def score(db: Session, payload: dict, model_id: int, today: date | None = None) -> int:
    """(Re)write the score of every active employee. The earlier score is kept to show the change."""
    today = today or date.today()
    history = History(db)
    ids = to_score(db, history.emps, today)
    existing = {s.employee_id: s for s in db.scalars(select(AttritionScore).options(lazyload(AttritionScore.employee)))}
    db.execute(delete(AttritionScore).where(AttritionScore.employee_id.not_in(ids or [-1])).execution_options(synchronize_session="fetch"))
    if not ids:
        db.flush()
        return 0
    used = payload["features"]
    x = history.matrix([(today, e) for e in ids])[used]
    prob, contrib = _predict(payload["booster"], x), contributions(payload["booster"], x)
    for i, e in enumerate(ids):
        reasons, factors = explain(used, x.iloc[i].tolist(), contrib[i])
        s = existing.get(e)
        if s is None:
            s = AttritionScore(employee_id=e)
            db.add(s)
        elif s.scored_on != today:
            s.previous_score = s.score
        s.model_id, s.score, s.reasons, s.factors, s.scored_on = model_id, round(float(prob[i]), 4), reasons, factors, today
    db.flush()
    return len(ids)
