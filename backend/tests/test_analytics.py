"""Analytics: data preparation, training, predictions, forecasts, cost calculations, turnaround, exports, settings and permissions."""
from __future__ import annotations

import io
import math
import random
from datetime import date, datetime, timedelta, timezone

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from app.core.config import settings
from app.core.errors import AppError
from app.core.permissions import Role
from app.models import (
    AnalyticsAlert, AnalyticsModel, Application, ApplicationStageHistory, Appraisal, AppraisalCycle, ApprovalRequest, ApprovalWorkflow, AttritionScore,
    AuditLog, BillableStatus, Candidate, ConsentRecord, Department, Designation, Employee, EmployeeMovement, EmployeeStatus, ExitCase, ExitStatus,
    FnfSettlement, FnfStatus, Grievance, HeadcountPlan, Job, Notification, Onboarding, PayrollRun, Payslip, Project, RoleChange, RunStatus, Site, Survey,
    SurveyQuestion, SurveyResponse,
)
from app.services import privacy
from app.services.analytics import anomalies, attrition, costs, export, forecast, overview, people, registry, turnaround, utilization
from app.services.analytics import data as D
from app.services.analytics import settings as cfg
from app.services.permissions import replace_role_permissions
from tests.conftest import make_employee, make_user

API = "/api/v1"
TODAY = date(2026, 11, 15)
SMALL = {"min_rows": 60, "min_exits": 5, "horizon_months": 6, "medium_percent": 15, "high_percent": 30}


# =========================================================================================
# Builders
# =========================================================================================
@pytest.fixture(autouse=True)
def _fresh_model_cache():
    registry._cache.clear()
    yield
    registry._cache.clear()


def lookup(db, model, code):
    return db.scalar(select(model).where(model.code == code))


def add_run(db, month: date, status=RunStatus.LOCKED) -> PayrollRun:
    run = PayrollRun(year=month.year, month=month.month, status=status)
    db.add(run)
    db.flush()
    return run


def add_slip(db, run, emp, gross=50_000, *, reimb=0, overtime=0, paid=None, employer=1_800, lop=0.0, held=False, ot_hours=0.0):
    dim = D.month_end(date(run.year, run.month, 1)).day
    paid = dim - lop if paid is None else paid
    fixed = round((gross - overtime) * paid / dim)  # loss of pay reduces the fixed part, as in payroll
    gross = fixed + overtime
    db.add(Payslip(run_id=run.id, employee_id=emp.id, days_in_month=dim, paid_days=paid, lop_days=lop, gross=gross, net_pay=gross + reimb - 2_000,
                   earnings={"basic": fixed, "hra": 0, "special_allowance": 0, "other_allowances": 0, "overtime": overtime, "reimbursements": reimb},
                   deductions={"pf": 1_800, "esic": 0, "pt": 200}, employer={"eps": 1_250, "epf_diff": employer - 1_250, "edli": 75, "pf_admin": 75, "esic": 0},
                   statutory={"ot_hours": ot_hours, **({"held_for_fnf": True} if held else {})}))


def months_back(n: int, today: date = TODAY) -> list[date]:
    """n complete months before this one, oldest first."""
    return [D.add_months(today, -k) for k in range(n, 0, -1)]


def leave_company(db, emp, resigned: date, last: date, kind="resignation", status=ExitStatus.COMPLETED):
    if status == ExitStatus.COMPLETED:
        emp.status, emp.exit_date = EmployeeStatus.EXITED, last
    elif status == ExitStatus.NOTICE:
        emp.status, emp.exit_date = EmployeeStatus.NOTICE, last
    case = ExitCase(employee_id=emp.id, kind=kind, resignation_date=resigned, notice_days=(last - resigned).days, policy_last_day=last, last_working_day=last, status=status)
    db.add(case)
    db.flush()
    return case


def filters(start=date(2026, 1, 1), end=TODAY, **kw) -> D.Filters:
    return D.Filters(start, end, **kw)


def utc(d: date, hour=10) -> datetime:
    return datetime(d.year, d.month, d.day, hour, tzinfo=timezone.utc)


def history(db, *, stayers=34, leavers=18, months=24, seed=3, today=TODAY):
    """Two years in which people with low ratings and little pay growth resign - enough for every model to train."""
    rng = random.Random(seed)
    dept, desig = lookup(db, Department, "ENG"), lookup(db, Designation, "SE")
    other = lookup(db, Department, "FIN")
    span = months_back(months, today)
    everyone = []
    for i in range(stayers + leavers):
        leaver = i >= stayers
        emp = Employee(employee_code=f"H{i:04d}", first_name=f"Person{i}", last_name="Test", email=f"h{i}@example.com", joining_date=span[0] - timedelta(days=rng.randint(120, 900)),
                       department_id=(dept if i % 2 else other).id, designation_id=desig.id, site_id=lookup(db, Site, "MUM" if i % 3 else "PUN").id)
        db.add(emp)
        everyone.append((emp, leaver))
    db.flush()
    cycles = {}
    for m in (span[1], span[7], span[13], span[19]):
        c = AppraisalCycle(name=f"Cycle {m}", period_start=m - timedelta(days=180), period_end=m, status="closed")
        db.add(c)
        db.flush()
        cycles[m] = c
    for i, (emp, leaver) in enumerate(everyone):
        end = None
        if leaver:
            resigned = span[8 + i % 12] + timedelta(days=10)
            end = resigned + timedelta(days=40)
            leave_company(db, emp, resigned, end)
        emp._end = end
        for m, c in cycles.items():
            if end is None or m < end:
                score = round(min(5, max(1, rng.gauss(2.6 if leaver else 4.0, 0.35))), 2)
                db.add(Appraisal(cycle_id=c.id, employee_id=emp.id, status="completed", score=score, rating="x", manager_submitted_at=utc(m + timedelta(days=5))))
    for k, m in enumerate(span):
        run = add_run(db, m)
        for emp, leaver in everyone:
            if emp.joining_date <= D.month_end(m) and (emp._end is None or emp._end >= m):
                growth = 1.0 if leaver else 1 + 0.08 * (k >= 6) + 0.08 * (k >= 18)
                add_slip(db, run, emp, round(50_000 * growth + (emp.id % 5) * 800), lop=rng.choice([0, 1, 2]) if leaver else rng.choice([0, 0, 0, 1]))
    db.commit()
    return [e for e, _ in everyone]


# =========================================================================================
# Data preparation
# =========================================================================================
def test_month_helpers_and_default_filters():
    assert D.add_months(date(2026, 1, 31), -1) == date(2025, 12, 1)
    assert D.month_end(date(2024, 2, 10)) == date(2024, 2, 29)
    assert D.months_between(date(2026, 1, 15), date(2026, 3, 1)) == [date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)]
    f = D.make_filters(None, None, None, None, None, TODAY)
    assert (f.start, f.end) == (date(2025, 12, 1), TODAY) and len(f.months) == 12 and not f.narrowed
    assert D.make_filters(None, date(2030, 1, 1), None, None, None, TODAY).end == TODAY  # the future is cut
    assert f.bucket(date(2026, 11, 1)) == (date(2026, 11, 1), TODAY)
    assert D.num(float("nan")) is None and D.pct(1, 0) is None and D.change(110, 100) == 10.0 and D.change(5, 0) is None
    with pytest.raises(AppError):
        D.make_filters(date(2026, 5, 1), date(2026, 4, 1), None, None, None, TODAY)
    with pytest.raises(AppError):
        D.make_filters(date(2010, 1, 1), TODAY, None, None, None, TODAY)


def test_employee_frame_keeps_notice_people_and_drops_undated_exits(db):
    a = make_employee(db, joining_date=date(2025, 1, 1))
    b = make_employee(db, joining_date=date(2025, 1, 1), status="notice", exit_date=date(2026, 10, 1))
    c = make_employee(db, joining_date=date(2025, 1, 1), status="exited", exit_date=date(2026, 6, 30))
    make_employee(db, status="exited")  # no date: can't be placed in time
    df = D.employees(db)
    assert set(df["id"]) == {a.id, b.id, c.id}
    assert D.on_rolls(df, TODAY).sum() == 2  # serving notice (or past the last day, settlement open) is still on the rolls
    assert D.on_rolls(df, date(2026, 6, 29)).sum() == 3 and D.on_rolls(df, date(2026, 6, 30)).sum() == 2
    assert list(D.employees(db, filters(ids=frozenset({a.id})))["id"]) == [a.id]
    assert D.employees(db, filters(ids=frozenset())).empty


def test_monthly_headcount_and_attrition_rate(db):
    for d in (date(2025, 1, 1), date(2025, 6, 1), date(2026, 2, 10)):
        make_employee(db, joining_date=d)
    gone = make_employee(db, joining_date=date(2025, 1, 1))
    leave_company(db, gone, date(2026, 1, 5), date(2026, 3, 15))
    db.commit()
    f = filters(date(2026, 1, 1), date(2026, 4, 30))
    rows = people.monthly(D.employees(db), f, D.voluntary_exits(db))
    assert [r["closing"] for r in rows] == [3, 4, 3, 3]
    assert [r["joined"] for r in rows] == [0, 1, 0, 0] and [r["exits"] for r in rows] == [0, 0, 1, 0] and rows[2]["resignations"] == 1
    s = people.summary(rows, f)
    average = (3 + 3.5 + 3.5 + 3) / 4
    assert s["exits"] == 1 and s["attrition_rate"] == round(1 / average * 365 / 120 * 100, 1)
    assert people.attrition_rate([], f) is None


def test_payslip_frame_uses_only_reviewed_and_locked_runs(db):
    e = make_employee(db)
    for m, status in ((date(2026, 8, 1), RunStatus.LOCKED), (date(2026, 9, 1), RunStatus.REVIEWED), (date(2026, 10, 1), RunStatus.DRAFT)):
        add_slip(db, add_run(db, m, status), e, 50_000, reimb=1_000)
    db.commit()
    df = D.payslips(db)
    assert len(df) == 2
    assert df["cost"].iloc[0] == 50_000 + 1_000 + 1_800 + 150  # gross + reimbursements + employer PF + EDLI and admin
    assert D.run_months(db) == [date(2026, 8, 1), date(2026, 9, 1)]
    assert len(D.payslips(db, [e.id], date(2026, 9, 1), date(2026, 9, 30))) == 1 and D.payslips(db, [-1]).empty


def test_project_history_follows_movements(db):
    phx, atl = lookup(db, Project, "PHX"), lookup(db, Project, "ATL")
    e = make_employee(db, project_id=atl.id)
    db.add(EmployeeMovement(employee_id=e.id, from_project_id=phx.id, to_project_id=atl.id, effective_date=date(2026, 5, 10)))
    db.commit()
    h = D.ProjectHistory(db, {e.id: atl.id, 999: phx.id})
    assert h.on(e.id, date(2026, 5, 9)) == phx.id and h.on(e.id, date(2026, 5, 10)) == atl.id and h.on(999, TODAY) == phx.id


def test_consent_refusal_uses_the_latest_record(db):
    a, b = make_employee(db), make_employee(db)
    for e, values in ((a, (True, False)), (b, (False, True))):
        for k, granted in enumerate(values):
            db.add(ConsentRecord(employee_id=e.id, purpose="analytics", granted=granted, recorded_at=utc(date(2026, 1, 1 + k))))
    db.commit()
    assert D.refused_analytics(db) == {a.id}


# =========================================================================================
# Attrition
# =========================================================================================
def test_training_rows_have_no_leakage(db):
    emps = {k: make_employee(db, joining_date=date(2025, 1, 1)) for k in ("stays", "resigns", "dismissed", "refuses")}
    leave_company(db, emps["resigns"], date(2026, 3, 10), date(2026, 5, 9))
    leave_company(db, emps["dismissed"], date(2026, 2, 1), date(2026, 4, 20), kind="termination")
    make_employee(db, joining_date=date(2026, 4, 1))  # too new until July
    db.commit()
    df = D.employees(db)
    resigned, others = attrition.exit_events(db, df)
    rows = attrition.design(df, resigned, others, {emps["refuses"].id}, 6, TODAY, date(2025, 10, 1))
    by = lambda k: {t: y for t, e, y in rows if e == emps[k].id}  # noqa: E731
    assert not by("refuses")
    assert max(t for t, *_ in rows) == date(2026, 4, 30)  # later months: the 6-month outcome isn't known yet
    assert min(t for t, *_ in rows) >= date(2025, 10, 31)  # not before payroll history starts
    assert by("resigns") == {date(2025, 10, 31): 1, date(2025, 11, 30): 1, date(2025, 12, 31): 1, date(2026, 1, 31): 1, date(2026, 2, 28): 1}  # nothing after the resignation
    assert not by("dismissed")  # left for another reason within 6 months of every month-end: outcome unknown
    assert set(by("stays").values()) == {0}
    assert all(joined <= t - timedelta(days=attrition.MIN_TENURE_DAYS) for t, e, _ in rows for joined in [df.loc[e, "joined"].date()])
    assert attrition.design(df, {}, {}, set(), 6, TODAY, None) == []


def test_exited_without_a_record_counts_as_a_resignation(db):
    e = make_employee(db, joining_date=date(2025, 1, 1), status="exited", exit_date=date(2026, 5, 1))
    resigned, others = attrition.exit_events(db, D.employees(db))
    assert resigned == {e.id: date(2026, 5, 1)} and others == {}


def test_features_only_know_the_past(db):
    dept, desig = lookup(db, Department, "ENG"), lookup(db, Designation, "SE")
    team = [make_employee(db, joining_date=date(2024, 1, 1), department_id=dept.id, designation_id=desig.id) for _ in range(4)]
    e = team[0]
    for k, m in enumerate(D.months_between(date(2026, 1, 1), date(2026, 8, 1))):
        run = add_run(db, m)
        for n, t in enumerate(team):
            base = 40_000 if t is e else 50_000 + n * 1_000
            add_slip(db, run, t, round(base * (1.1 if m >= date(2026, 4, 1) and t is e else 1)), lop=3 if t is e and k == 1 else 0, ot_hours=12 if t is e else 0)
    cycle = AppraisalCycle(name="C", period_start=date(2025, 1, 1), period_end=date(2025, 12, 31), status="closed")
    db.add(cycle)
    db.flush()
    db.add(Appraisal(cycle_id=cycle.id, employee_id=e.id, status="completed", score=4.2, manager_submitted_at=utc(date(2026, 3, 20))))
    db.add(RoleChange(employee_id=e.id, to_designation_id=desig.id, effective_date=date(2026, 5, 15)))
    db.add(BillableStatus(employee_id=e.id, status="bench", start_date=date(2026, 1, 1), end_date=date(2026, 3, 31)))
    db.add(BillableStatus(employee_id=e.id, status="billable", start_date=date(2026, 4, 1)))
    survey = Survey(title="Check-in", anonymous=False, status="closed")
    survey.questions.append(SurveyQuestion(position=0, text="Happy?", kind="rating"))
    db.add(survey)
    db.flush()
    db.add(SurveyResponse(survey_id=survey.id, employee_id=e.id, respondent_key="k", department_id=dept.id, answers={str(survey.questions[0].id): 2}, submitted_at=utc(date(2026, 6, 1))))
    db.commit()
    h = attrition.History(db)
    march, july = h.features(e.id, date(2026, 2, 28)), h.features(e.id, date(2026, 7, 31))
    assert math.isnan(march["rating"]) and july["rating"] == 4.2  # known only from the day it was submitted
    assert march["pay_vs_peers"] == pytest.approx(40_000 / 51_500, rel=0.01)  # median of 40, 51, 52 and 53 thousand
    assert math.isnan(march["months_since_raise"]) and july["months_since_raise"] == pytest.approx(4, abs=0.2) and july["last_raise_pct"] == pytest.approx(10, abs=0.1)
    assert march["absence_rate"] == pytest.approx(3 / 59, abs=0.001) and july["absence_rate"] == 0
    assert march["role_changes"] == 0 and july["role_changes"] == 1 and july["months_in_role"] < 3 < march["months_in_role"]
    assert march["bench_share"] == 1 and 0 < july["bench_share"] < 1
    assert math.isnan(march["engagement"]) and july["engagement"] == 2
    assert july["overtime_hours"] == 12 and july["pay_level"] == 0.25  # the lowest paid of four


def test_anonymous_answers_are_used_only_as_group_averages(db):
    dept = lookup(db, Department, "ENG")
    e = make_employee(db, joining_date=date(2024, 1, 1), department_id=dept.id)
    s = Survey(title="Pulse", anonymous=True, status="closed")
    s.questions.append(SurveyQuestion(position=0, text="Happy?", kind="rating"))
    db.add(s)
    db.flush()
    q = str(s.questions[0].id)
    for n in range(2):
        db.add(SurveyResponse(survey_id=s.id, respondent_key=f"k{n}", department_id=dept.id, answers={q: 1}, submitted_at=utc(date(2026, 5, 1))))
    db.commit()
    assert math.isnan(attrition.History(db).features(e.id, TODAY)["engagement"])  # two answers: too few
    db.add(SurveyResponse(survey_id=s.id, respondent_key="k3", department_id=dept.id, answers={q: 4}, submitted_at=utc(date(2026, 5, 1))))
    db.commit()
    assert attrition.History(db).features(e.id, TODAY)["engagement"] == 2


def test_attrition_training_prediction_and_reasons(db):
    people_ = history(db)
    out = attrition.train(db, SMALL, TODAY)
    assert out["accuracy"] > 0.75 and out["metrics"]["auc"] == out["accuracy"]  # AUC on people the model has not seen
    assert out["rows_used"] > 300 and out["metrics"]["resignations"] >= 10 and out["metrics"]["bands"]["high"]["left"] > out["metrics"]["bands"]["low"]["left"]
    assert "rating" in out["features"] and "Engagement score" in out["metrics"]["not_used"]  # no survey data: left out
    assert not any(w in " ".join(attrition.FEATURES).lower() for w in ("gender", "age_", "birth", "religion", "caste"))
    assert sum(i["share"] for i in out["metrics"]["importance"]) == pytest.approx(100, abs=1)

    model = AnalyticsModel(kind="attrition", version=1, rows_used=1)
    db.add(model)
    db.flush()
    weak = next(e for e in people_ if e.status == "active")
    last = db.scalar(select(AppraisalCycle).order_by(AppraisalCycle.period_end.desc()))
    row = db.scalar(select(Appraisal).where(Appraisal.cycle_id == last.id, Appraisal.employee_id == weak.id))
    row.score = 1.8
    db.commit()
    n = attrition.score(db, out["payload"], model.id, TODAY)
    db.commit()
    scores = {s.employee_id: s for s in db.scalars(select(AttritionScore)).unique()}
    assert n == len(scores) == sum(1 for e in people_ if e.status == "active")
    ranked = sorted(scores.values(), key=lambda s: -s.score)
    assert weak.id in {s.employee_id for s in ranked[:3]}  # the only active person with a poor rating
    assert any("rating" in r["text"].lower() for r in scores[weak.id].reasons) and all(r["contribution"] > 0 for r in scores[weak.id].reasons)
    assert len(scores[weak.id].factors) == len(out["features"]) and scores[weak.id].previous_score is None

    # scored again on a later day: the earlier score is kept, people who leave lose theirs
    before = scores[weak.id].score
    leave_company(db, people_[1], TODAY, TODAY + timedelta(days=30), status=ExitStatus.NOTICE)
    db.commit()
    attrition.score(db, out["payload"], model.id, TODAY + timedelta(days=1))
    db.commit()
    db.expire_all()
    again = {s.employee_id: s for s in db.scalars(select(AttritionScore)).unique()}
    assert again[weak.id].previous_score == before and people_[1].id not in again and len(again) == n - 1


def test_contributions_add_up_and_better_ratings_never_raise_the_risk(db):
    import numpy as np
    import xgboost as xgb

    history(db)
    payload = attrition.train(db, SMALL, TODAY)["payload"]
    used, booster = payload["features"], payload["booster"]
    h = attrition.History(db)
    ids = attrition.to_score(db, h.emps, TODAY)
    x = h.matrix([(TODAY, e) for e in ids])[used]
    margin = booster.predict(xgb.DMatrix(x, feature_names=used), output_margin=True)
    full = booster.predict(xgb.DMatrix(x, feature_names=used), pred_contribs=True)
    assert np.allclose(full.sum(axis=1), margin, atol=1e-3)
    assert np.allclose(attrition.contributions(booster, x), full[:, :-1])
    low, high = x.copy(), x.copy()
    low["rating"], high["rating"] = 2.0, 4.8
    assert (attrition._predict(booster, high) <= attrition._predict(booster, low) + 1e-6).all()


def test_who_is_scored(db):
    active = make_employee(db, joining_date=date(2024, 1, 1))
    make_employee(db, joining_date=TODAY - timedelta(days=30))  # first three months
    refused = make_employee(db, joining_date=date(2024, 1, 1))
    db.add(ConsentRecord(employee_id=refused.id, purpose="analytics", granted=False))
    pending = make_employee(db, joining_date=date(2024, 1, 1))
    leave_company(db, pending, TODAY, TODAY + timedelta(days=60), status=ExitStatus.PENDING)
    erased = make_employee(db, joining_date=date(2024, 1, 1))
    erased.anonymized = True
    withdrawn = make_employee(db, joining_date=date(2024, 1, 1))
    leave_company(db, withdrawn, date(2026, 5, 1), date(2026, 7, 1), status=ExitStatus.WITHDRAWN)
    db.commit()
    assert set(attrition.to_score(db, D.employees(db), TODAY)) == {active.id, withdrawn.id}


def test_bands_and_descriptions():
    assert [cfg.band(p, SMALL) for p in (0.05, 0.15, 0.2999, 0.30)] == ["low", "medium", "medium", "high"]
    assert attrition.describe("pay_vs_peers", 0.8) == "Paid 20% less than others in the role"
    assert attrition.describe("months_since_raise", 30) == "No pay increase for 2.5 years"
    assert attrition.describe("trainings", 1) == "1 training in 12 months" and attrition.describe("trainings", 0) == "No training in 12 months"
    assert attrition.describe("rating", float("nan")) == "Latest appraisal rating: not recorded"
    assert all(isinstance(attrition.describe(k, 1.0), str) for k in attrition.FEATURES)
    reasons, factors = attrition.explain(["rating", "late_rate"], [2.0, float("nan")], [0.4, 0.9])
    assert [r["key"] for r in reasons] == ["rating"] and len(factors) == 2  # a missing value is never given as a reason


def test_scores_disappear_at_once_after_a_resignation_or_refusal(db, client, auth_as):
    a, b, c = (make_employee(db, joining_date=date(2024, 1, 1)) for _ in range(3))
    model = AnalyticsModel(kind="attrition", version=1, rows_used=1)
    db.add(model)
    db.flush()
    for e in (a, b, c):
        db.add(AttritionScore(employee_id=e.id, model_id=model.id, score=0.4, scored_on=date.today()))
    db.commit()
    user, h = auth_as(Role.HR)
    assert client.get(f"{API}/analytics/attrition/{a.id}", headers=h).status_code == 200
    leave_company(db, a, date.today(), date.today() + timedelta(days=60), status=ExitStatus.PENDING)
    privacy.record_consent(db, b.id, "analytics", False, by_user_id=user.id, ip=None)
    db.commit()
    assert [s.employee_id for s in overview.scores(db, D.employees(db))] == [c.id]
    assert client.get(f"{API}/analytics/attrition/{a.id}", headers=h).status_code == 404 and client.get(f"{API}/analytics/attrition/{b.id}", headers=h).status_code == 404
    assert db.scalar(select(AttritionScore).where(AttritionScore.employee_id == b.id)) is None  # deleted, not only hidden


def test_erasure_removes_the_score(db):
    e = make_employee(db)
    model = AnalyticsModel(kind="attrition", version=1, rows_used=1)
    db.add(model)
    db.flush()
    db.add(AttritionScore(employee_id=e.id, model_id=model.id, score=0.4, scored_on=TODAY))
    db.commit()
    privacy.erase_employee(db, e)
    db.commit()
    assert db.scalar(select(func.count()).select_from(AttritionScore)) == 0
    assert not db.scalars(select(AuditLog).where(AuditLog.entity_type == "an_attrition_scores")).all()  # the audit log keeps no copy


# =========================================================================================
# Forecast
# =========================================================================================
def test_holt_winters_forecasts():
    flat = forecast.fit_series([40.0] * 24)
    assert all(p["value"] == pytest.approx(40, abs=0.01) and p["low"] == pytest.approx(p["high"], abs=0.01) for p in forecast.predict(flat, 6))
    grow = forecast.fit_series([20.0 + k for k in range(24)])
    ahead = forecast.predict(grow, 12)
    assert grow["method"] != "Level" and ahead[0]["value"] == pytest.approx(44, abs=1) and ahead[-1]["value"] > ahead[0]["value"]
    rng = random.Random(1)
    noisy = forecast.fit_series([50 + rng.gauss(0, 2) for _ in range(24)])
    p = forecast.predict(noisy, 12)
    widths = [x["high"] - x["low"] for x in p]
    assert widths == sorted(widths) and widths[0] > 1  # less certain further ahead
    assert noisy["mape"] < 0.1 and forecast.holdout(24) == 6 and forecast.holdout(12) == 3
    assert min(x["low"] for x in forecast.predict(forecast.fit_series([3, 1, 0, 2, 0, 1, 0, 0, 1, 0, 2, 0.0]), 6)) >= 0


def test_season_is_found_in_three_years_of_data():
    values = [50 + 8 * math.sin(k / 12 * 2 * math.pi) for k in range(48)]
    fit = forecast.fit_series(values)
    assert fit["method"] == "Damped trend and season"
    assert [p["value"] for p in forecast.predict(fit, 12)] == pytest.approx([50 + 8 * math.sin(k / 12 * 2 * math.pi) for k in range(48, 60)], abs=1.5)


def test_hiring_plan_rounds_without_losing_people():
    assert forecast.hiring_plan(50, [50, 50, 50, 50], [0.5, 0.5, 0.5, 0.5]) == [1, 0, 1, 0]
    assert forecast.hiring_plan(50, [52, 54, 56], [1, 1, 1]) == [3, 3, 3]
    assert forecast.hiring_plan(50, [47, 44], [1, 1]) == [0, 0]  # shrinking faster than people leave
    assert sum(forecast.hiring_plan(50, [50 + 0.3 * k for k in range(1, 13)], [0.2] * 12)) == 6


def test_forecast_not_enough_data_and_too_small(db):
    make_employee(db, joining_date=date(2026, 9, 1))
    out = forecast.compute(db, filters(), 6, None, 18, TODAY)
    assert out["status"] == "not_enough_data" and out["need"][0]["need"] == 18
    for m in months_back(20):
        add_run(db, m)
    db.commit()
    assert forecast.compute(db, filters(), 6, None, 18, TODAY)["status"] == "too_small"


def test_forecast_with_known_exits_and_department_plans(db):
    emps = history(db)
    eng = lookup(db, Department, "ENG")
    db.add(HeadcountPlan(year=TODAY.year, department_id=eng.id, planned=30))
    job = Job(code="JOB-9", title="Dev", department_id=eng.id, openings=3, status="open")
    db.add(job)
    serving = [e for e in emps if e.status == "active"][:2]
    for e in serving:
        leave_company(db, e, TODAY, date(2026, 12, 20), status=ExitStatus.NOTICE)
    db.commit()
    trained = forecast.train(db, {"min_months": 18}, TODAY)
    assert trained["accuracy"] > 0.8 and "all" in trained["payload"]["scopes"] and f"dept:{eng.id}" in trained["payload"]["scopes"]
    out = forecast.compute(db, filters(), 6, trained["payload"], 18, TODAY)
    assert out["status"] == "ok" and out["saved_model"] and len(out["forecast"]) == 6 and out["forecast"][0]["label"] == "Nov 26"
    december = out["forecast"][1]
    assert december["known_exits"] == 2 and december["exits"] >= 2  # people serving notice are certain
    assert out["summary"]["hires"] == sum(r["hires"] for r in out["forecast"]) and all(r["low"] <= r["headcount"] <= r["high"] for r in out["forecast"])
    dept = next(d for d in out["departments"] if d["id"] == eng.id)
    assert dept["plan"] == 30 and dept["hires_plan"] >= 30 - dept["current"] and dept["open_positions"] == 3 and dept["to_open"] == dept["hires_plan"] - 3
    assert len(forecast.compute(db, filters(), 12, trained["payload"], 18, TODAY)["forecast"]) == 12
    # another scope is fitted on the spot; a manager's view never shows company plans or requisitions
    mine = frozenset(e.id for e in emps[:20])
    scoped = forecast.compute(db, filters(ids=mine), 3, trained["payload"], 18, TODAY)
    assert scoped["status"] == "ok" and not scoped["saved_model"] and scoped["summary"]["hires_plan"] is None and all(d["open_positions"] == 0 for d in scoped["departments"])


# =========================================================================================
# Utilization
# =========================================================================================
def bill(db, emp, status, start, end=None, project=None):
    db.add(BillableStatus(employee_id=emp.id, status=status, start_date=start, end_date=end, project_id=project.id if project else None))


def test_utilization_by_month_department_and_project(db):
    eng, ops = lookup(db, Department, "ENG"), lookup(db, Department, "OPS")
    phx, atl = lookup(db, Project, "PHX"), lookup(db, Project, "ATL")
    a = make_employee(db, department_id=eng.id, project_id=phx.id)
    b = make_employee(db, department_id=ops.id, project_id=atl.id)
    c = make_employee(db, department_id=ops.id)
    bill(db, a, "billable", date(2026, 9, 1), date(2026, 9, 20), phx)
    bill(db, a, "bench", date(2026, 9, 21), date(2026, 9, 30))
    bill(db, b, "bench", date(2026, 9, 1))  # open: counts until today
    bill(db, c, "non_billable", date(2026, 9, 1))
    db.commit()
    out = utilization.compute(db, filters(date(2026, 9, 1), date(2026, 10, 31)), TODAY)
    sept = out["trend"][0]
    assert (sept["billable"], sept["bench"], sept["non_billable"]) == (20, 40, 30) and sept["billable_pct"] == 33.3 and sept["bench_pct"] == 66.7
    assert out["trend"][1]["billable"] == 0 and out["trend"][1]["bench"] == 31
    depts = {d["name"]: d for d in out["departments"]}
    assert depts["Engineering"]["billable_pct"] == 66.7 and depts["Operations"]["billable_pct"] == 0 and depts["Engineering"]["trend"] == [66.7, None]
    projects = {p["name"]: p for p in out["projects"]}
    assert projects["Phoenix Platform"]["bench"] == 10 and projects["Atlas Migration"]["bench"] == 61  # bench time goes to the assigned project
    assert out["now"] == {"billable": 0, "bench": 1, "non_billable": 1, "not_tracked": 1, "people": 3}
    assert out["bench"][0]["days"] == (TODAY - date(2026, 9, 1)).days + 1
    only = utilization.compute(db, filters(date(2026, 9, 1), date(2026, 10, 31), department_id=eng.id), TODAY)
    assert only["total"]["billable_pct"] == 66.7 and only["now"]["people"] == 1


def test_utilization_stops_when_someone_leaves(db):
    e = make_employee(db, department_id=lookup(db, Department, "ENG").id, status="exited", exit_date=date(2026, 9, 10))
    bill(db, e, "billable", date(2026, 9, 1))  # never closed
    db.commit()
    out = utilization.compute(db, filters(date(2026, 9, 1), date(2026, 10, 31)), TODAY)
    assert [t["billable"] for t in out["trend"]] == [10, 0] and out["now"]["billable"] == 0


def test_low_utilization_alerts_are_sent_once_a_month(db):
    eng, ops = lookup(db, Department, "ENG"), lookup(db, Department, "OPS")
    hr = make_user(db, Role.HR)
    low = make_employee(db, department_id=ops.id)
    bill(db, low, "bench", date(2026, 9, 1))
    ok = make_employee(db, department_id=eng.id)
    bill(db, ok, "billable", date(2026, 7, 1), date(2026, 9, 30), lookup(db, Project, "PHX"))
    bill(db, ok, "billable", date(2026, 10, 1), date(2026, 10, 24), lookup(db, Project, "PHX"))
    bill(db, ok, "bench", date(2026, 10, 25))
    db.commit()
    found = utilization.compute(db, filters(date(2026, 6, 1)), TODAY)
    kinds = {a["key"]: a for a in found["alerts"]}
    assert found["alert_month"] == "Oct 26"  # the running month is not complete
    assert kinds["low:Operations"]["severity"] == "danger" and kinds[f"bench:{low.id}"]["severity"] == "danger"  # 76 days: more than twice 30
    assert kinds["drop:Engineering"]["title"].startswith("Engineering: down to 77.4%")
    assert f"bench:{ok.id}" not in kinds  # 22 days on the bench
    assert utilization.send_alerts(db, TODAY) == 3
    db.commit()
    assert utilization.send_alerts(db, TODAY + timedelta(days=1)) == 0  # not again this month
    note = db.scalars(select(Notification).where(Notification.user_id == hr.id)).all()
    assert len(note) == 1 and note[0].link == "/analytics/utilization" and db.scalar(select(func.count()).select_from(AnalyticsAlert)) == 3
    assert not any(low.full_name in a.title + a.body for a in db.scalars(select(AnalyticsAlert)))  # stored alerts keep no names


# =========================================================================================
# Costs and anomalies
# =========================================================================================
def test_cost_totals_groups_and_month_on_month(db):
    eng, fin = lookup(db, Department, "ENG"), lookup(db, Department, "FIN")
    phx, atl = lookup(db, Project, "PHX"), lookup(db, Project, "ATL")
    a = make_employee(db, department_id=eng.id, project_id=atl.id)
    b = make_employee(db, department_id=fin.id, project_id=phx.id)
    db.add(EmployeeMovement(employee_id=a.id, from_project_id=phx.id, to_project_id=atl.id, effective_date=date(2026, 9, 1)))
    for m, pay in ((date(2026, 8, 1), 50_000), (date(2026, 9, 1), 55_000)):
        run = add_run(db, m)
        add_slip(db, run, a, pay, reimb=2_000)
        add_slip(db, run, b, 30_000)
    add_slip(db, add_run(db, date(2026, 10, 1), RunStatus.DRAFT), a, 99_000)
    db.commit()
    out = costs.compute(db, filters(date(2026, 8, 1), TODAY))
    extra = 1_800 + 150
    aug, sept = 50_000 + 2_000 + 30_000 + 2 * extra, 55_000 + 2_000 + 30_000 + 2 * extra
    assert out["draft_months"] == ["Oct 26"] and out["total"] == aug + sept and out["average"] == round((aug + sept) / 2)
    assert [t["total"] for t in out["trend"]] == [aug, sept, None, None]  # draft and future months stay empty
    assert out["latest"]["label"] == "Sep 26" and out["latest"]["change"] == round((sept - aug) / aug * 100, 1) and out["per_head"] == round((aug + sept) / 4)
    trend = out["trend"][0]
    assert (trend["gross"], trend["employer"], trend["reimbursements"], trend["exit_payments"]) == (80_000, 2 * extra, 2_000, 0)
    depts = {d["name"]: d for d in out["departments"]}
    assert depts["Engineering"]["total"] == 2 * (2_000 + extra) + 105_000 and depts["Finance"]["change"] == 0 and round(sum(d["share"] for d in depts.values())) == 100
    projects = {p["name"]: p["total"] for p in out["projects"]}
    assert projects["Atlas Migration"] == 57_000 + extra and projects["Phoenix Platform"] == 52_000 + extra + 2 * (30_000 + extra)  # a moved in September
    row = out["employees"][0]
    assert row["id"] == a.id and row["months"] == 2 and row["change"] == D.change(57_000 + extra, 52_000 + extra)
    assert costs.compute(db, filters(date(2026, 8, 1), TODAY, department_id=fin.id))["total"] == 2 * (30_000 + extra)
    assert costs.compute(db, filters(date(2026, 1, 1), date(2026, 3, 31)))["has_data"] is False


def test_exit_payments_are_added_once(db):
    e = make_employee(db)
    case = leave_company(db, e, date(2026, 8, 1), date(2026, 9, 20))
    db.add(FnfSettlement(exit_id=case.id, status=FnfStatus.APPROVED, total_earnings=0, calculation={"months": [{"year": 2026, "month": 8, "gross": 50_000}, {"year": 2026, "month": 9, "gross": 33_000}]},
                         earnings=[{"code": "salary", "label": "Salary", "amount": 83_000}, {"code": "gratuity", "label": "Gratuity", "amount": 40_000}, {"code": "leave", "label": "Leave", "amount": 10_000}]))
    add_slip(db, add_run(db, date(2026, 8, 1)), e, 50_000, held=True)  # paid through the settlement, but it has a payslip
    add_run(db, date(2026, 9, 1))  # locked without a payslip for this person
    db.commit()
    out = costs.compute(db, filters(date(2026, 8, 1), date(2026, 9, 30)))
    assert out["trend"][0]["gross"] == 50_000 and out["trend"][0]["exit_payments"] == 0  # August salary is not counted twice
    assert out["trend"][1]["exit_payments"] == 33_000 + 40_000 + 10_000


def test_exit_payments_wait_for_the_final_payroll_of_their_month(db):
    e = make_employee(db)
    case = leave_company(db, e, date(2026, 8, 1), date(2026, 10, 20))
    db.add(FnfSettlement(exit_id=case.id, status=FnfStatus.APPROVED, earnings=[{"code": "gratuity", "label": "Gratuity", "amount": 40_000}], calculation={"months": []}))
    add_slip(db, add_run(db, date(2026, 9, 1)), e, 50_000)
    add_run(db, date(2026, 10, 1), RunStatus.DRAFT)
    db.commit()
    assert [t["total"] for t in costs.compute(db, filters(date(2026, 9, 1), date(2026, 10, 31)))["trend"]] == [50_000 + 1_950, None]


def test_payroll_anomalies_are_found_with_reasons(db):
    emps = history(db)
    target = next(e for e in emps if e.status == "active")
    month = months_back(1)[0]
    run = db.scalar(select(PayrollRun).where(PayrollRun.year == month.year, PayrollRun.month == month.month))
    slip = db.scalar(select(Payslip).where(Payslip.run_id == run.id, Payslip.employee_id == target.id))
    slip.gross, slip.earnings = slip.gross * 2, {**slip.earnings, "basic": slip.gross * 2}
    db.commit()
    out = anomalies.train(db, {"min_rows": 100, "min_months": 6, "flag_percent": 3})
    assert out["rows_used"] == db.scalar(select(func.count()).select_from(Payslip)) and out["accuracy"] >= 0.7  # wrong test payslips found
    assert out["metrics"]["test_errors"]["false_alarms"] < 0.1
    f = D.make_filters(date(2026, 9, 1), TODAY, None, None, None, TODAY)
    found = anomalies.detect(db, out["payload"], f, D.employees(db))["payslips"]
    hit = next(a for a in found if a["employee_id"] == target.id)
    assert any(r.startswith("Pay per day is 100% above") for r in hit["reasons"]) and hit["gross"] > hit["expected"] * 1.9
    assert len(found) <= 4 and all(a["reasons"] for a in found)
    other = anomalies.detect(db, out["payload"], D.Filters(f.start, f.end, ids=frozenset({emps[1].id})), D.employees(db, D.Filters(f.start, f.end, ids=frozenset({emps[1].id}))))
    assert all(a["employee_id"] == emps[1].id for a in other["payslips"])
    need = anomalies.requirements(db, {"min_rows": 10_000, "min_months": 6})
    assert not need["ok"] and need["need"][0]["have"] == out["rows_used"]


def test_small_differences_are_not_reported():
    import pandas as pd

    base = {"gross": 50_000.0, "usual_daily": 1_666.0, "paid_days": 30.0, "usual_month": 50_000.0, "pay_ratio": 0.0, "overtime_share": 0.0, "reimbursement_share": 0.0, "lop_days": 0.0, "deduction_shift": 0.0}
    assert anomalies.slip_reasons(pd.Series(base)) == []
    assert anomalies.slip_reasons(pd.Series({**base, "pay_ratio": math.log(1.1), "gross": 55_000.0})) == []  # a normal increment
    tiny = {**base, "pay_ratio": math.log(1.3), "gross": 2_166.0, "paid_days": 1.0}
    assert anomalies.slip_reasons(pd.Series(tiny)) == []  # one day's pay is not worth reporting
    assert anomalies.slip_reasons(pd.Series({**base, "lop_days": 6.0})) == ["6 days without pay"]
    assert not anomalies.extreme(pd.DataFrame([base, tiny])).any()
    assert anomalies.extreme(pd.DataFrame([{**base, "pay_ratio": math.log(2), "gross": 100_000.0}, {**base, "reimbursement_share": 0.5}])).all()


# =========================================================================================
# Turnaround
# =========================================================================================
TARGETS = cfg.DEFAULTS["targets"]


def test_hiring_and_requisition_turnaround(db):
    eng = lookup(db, Department, "ENG")
    boss = make_user(db, Role.MANAGER)
    job = Job(code="JOB-1", title="Dev", department_id=eng.id, status="open", openings=2, created_at=utc(date(2026, 9, 1)), hiring_manager_id=boss.id)
    db.add(job)
    db.flush()
    for k, joined in enumerate((date(2026, 10, 21), date(2026, 11, 10), None)):
        c = Candidate(full_name=f"C{k}", email=f"c{k}@example.com")
        db.add(c)
        db.flush()
        start = date(2026, 9, 11) if joined else date(2026, 9, 1)
        a = Application(job_id=job.id, candidate_id=c.id, stage="joined" if joined else "interview", created_at=utc(start))
        db.add(a)
        db.flush()
        db.add(ApplicationStageHistory(application_id=a.id, to_stage="applied", changed_at=utc(start)))
        db.add(ApplicationStageHistory(application_id=a.id, from_stage="applied", to_stage="interview", changed_at=utc(start + timedelta(days=10))))
        if joined:
            db.add(ApplicationStageHistory(application_id=a.id, from_stage="interview", to_stage="joined", changed_at=utc(joined)))
    db.commit()
    out = turnaround.compute(db, filters(), TARGETS, None, utc(TODAY))
    by = {p["key"]: p for p in out["processes"]}
    assert list(by) == ["hiring", "requisition", "onboarding", "approvals", "grievances"]
    h = by["hiring"]
    assert (h["closed"], h["average"], h["median"], h["within_target"]) == (2, 50.0, 50.0, 50) and h["groups"][0]["name"] == "Engineering"
    assert (h["open"], h["overdue"], h["oldest"]) == (1, 1, 75.0) and h["overdue_items"][0]["ref"] == "Dev"
    assert by["requisition"]["closed"] == 1 and by["requisition"]["average"] == 50.0  # opened 1 Sep, first candidate joined 21 Oct
    assert h["trend"][out["labels"].index("Oct 26")] == 40.0 and h["trend"][out["labels"].index("Nov 26")] == 60.0
    assert out["stages"] == [{"stage": "Applied", "days": 10.0, "moves": 3}, {"stage": "Interview", "days": 40.0, "moves": 2}]
    early = turnaround.compute(db, filters(date(2026, 1, 1), date(2026, 10, 31)), TARGETS, None, utc(TODAY))
    assert early["processes"][0]["closed"] == 1
    assert turnaround.compute(db, filters(department_id=lookup(db, Department, "FIN").id), TARGETS, None)["processes"][0]["closed"] == 0
    # managers see their own requisitions only, and no grievances
    mine = turnaround.compute(db, filters(ids=frozenset()), TARGETS, boss)
    assert mine["processes"][0]["closed"] == 2 and "grievances" not in {p["key"] for p in mine["processes"]}
    assert turnaround.compute(db, filters(ids=frozenset()), TARGETS, make_user(db, Role.MANAGER))["processes"][0]["closed"] == 0
    assert "site filter" in turnaround.compute(db, filters(site_id=1), TARGETS, None)["processes"][0]["note"]


def test_onboarding_approval_and_grievance_turnaround(db):
    eng, fin = lookup(db, Department, "ENG"), lookup(db, Department, "FIN")
    e = make_employee(db, department_id=eng.id)
    user = make_user(db, Role.EMPLOYEE, employee=e)
    db.add(Onboarding(full_name="A", designation="Dev", department_id=eng.id, joining_date=date(2026, 10, 5), status="completed", created_at=utc(date(2026, 10, 1)), completed_at=utc(date(2026, 10, 13))))
    db.add(Onboarding(full_name="B", designation="Dev", department_id=fin.id, joining_date=date(2026, 10, 5), status="in_progress", created_at=utc(date(2026, 10, 1))))
    db.add(Onboarding(full_name="C", designation="Dev", joining_date=date(2026, 10, 5), status="cancelled", created_at=utc(date(2026, 10, 1))))
    flow = db.scalar(select(ApprovalWorkflow).where(ApprovalWorkflow.code == "leave_request"))
    for status, days_ in (("approved", 1), ("rejected", 5), ("cancelled", 2)):
        db.add(ApprovalRequest(workflow_id=flow.id, module="x", entity_type="t", entity_id="1", title=status, requested_by_id=user.id, status=status,
                               created_at=utc(date(2026, 10, 1)), completed_at=utc(date(2026, 10, 1 + days_))))
    db.add(ApprovalRequest(workflow_id=flow.id, module="x", entity_type="t", entity_id="1", title="waiting", requested_by_id=user.id, created_at=utc(date(2026, 11, 1))))
    for n, (anon, days_) in enumerate(((True, 4), (False, 16))):
        db.add(Grievance(reference=f"G{n}", employee_id=None if anon else e.id, reporter_key="k", anonymous=anon, subject="s", description="d", category="other", priority="low" if anon else "high",
                         classified_by="rules", status="resolved", created_at=utc(date(2026, 10, 1)), resolved_at=utc(date(2026, 10, 1 + days_))))
    db.commit()
    by = {p["key"]: p for p in turnaround.compute(db, filters(), TARGETS, None, utc(TODAY))["processes"]}
    assert (by["onboarding"]["average"], by["onboarding"]["closed"], by["onboarding"]["open"], by["onboarding"]["overdue"]) == (12.0, 1, 1, 1)
    assert (by["approvals"]["closed"], by["approvals"]["average"], by["approvals"]["within_target"], by["approvals"]["overdue"]) == (2, 3.0, 50, 1)
    assert by["grievances"]["average"] == 10.0 and {g["name"] for g in by["grievances"]["groups"]} == {"Low priority", "High priority"}
    narrowed = {p["key"]: p for p in turnaround.compute(db, filters(department_id=eng.id), TARGETS, None, utc(TODAY))["processes"]}
    assert narrowed["grievances"]["closed"] == 1 and narrowed["approvals"]["closed"] == 2  # anonymous grievances have no department
    strict = {p["key"]: p for p in turnaround.compute(db, filters(), {**TARGETS, "approvals": 0.5}, None, utc(TODAY))["processes"]}
    assert strict["approvals"]["within_target"] == 0


# =========================================================================================
# Model management
# =========================================================================================
def _lower_minimums(db):
    cfg.put(db, {"attrition": {"min_rows": 60, "min_exits": 5}, "anomaly": {"min_rows": 100}, "forecast": {"min_months": 12}}, None)
    db.commit()


def test_training_needs_enough_data(db):
    r = registry.train(db, "attrition")
    assert not r["ok"] and r["code"] == "not_enough_data" and "0 of 300 employee-months of history" in r["message"]
    assert db.scalar(select(func.count()).select_from(AnalyticsModel)) == 0
    s = registry.status(db, "attrition")
    assert s["state"] == "not_enough_data" and s["need"][1]["need"] == 15 and s["model"] is None
    with pytest.raises(AppError):
        registry.train(db, "nonsense")


def test_versions_files_and_checksums(db):
    today = date.today()
    history(db, today=today)
    _lower_minimums(db)
    user = make_user(db, Role.HR)
    first = registry.train_all(db, user)
    db.commit()
    assert all(r["ok"] for r in first), first
    rows = {m.kind: m for m in db.scalars(select(AnalyticsModel)).unique()}
    assert set(rows) == {"attrition", "forecast", "anomaly"}
    for m in rows.values():
        path = settings.model_dir / m.filename
        assert path.exists() and m.version == 1 and m.rows_used > 0 and m.accuracy is not None and m.trained_by_id == user.id and m.sha256 == registry._sha256(path)
        assert registry.status(db, m.kind)["state"] == "ready"
    assert db.scalar(select(func.count()).select_from(AttritionScore)) > 20
    again = registry.train(db, "forecast", user)
    db.commit()
    db.expire_all()
    assert again["version"] == 2 and rows["forecast"].status == "archived" and registry.latest(db, "forecast").version == 2
    # predictions survive a restart (loaded from the file)
    registry._cache.clear()
    row, payload = registry.load(db, "attrition")
    assert payload["horizon_months"] == 6 and registry.load(db, "attrition")[1] is payload
    # a changed file is refused and replaced at the next start
    registry._cache.clear()
    (settings.model_dir / row.filename).write_bytes(b"tampered")
    assert registry.load(db, "attrition") is None and registry.status(db, "attrition")["state"] == "not_trained"
    assert registry.refresh_scores(db) == 0
    out = registry.retrain_stale(db)
    assert [r["kind"] for r in out] == ["attrition"] and registry.latest(db, "attrition").version == 2
    assert registry.latest(db, "attrition").trigger == "auto" and registry.latest(db, "attrition").trained_by_id is None


def test_old_models_are_retrained_and_old_files_removed(db, monkeypatch):
    monkeypatch.setattr(registry, "KEEP_FILES", 2)
    history(db, today=date.today())
    _lower_minimums(db)
    for _ in range(registry.KEEP_FILES + 2):
        registry.train(db, "anomaly")
    db.commit()
    rows = db.scalars(select(AnalyticsModel).where(AnalyticsModel.kind == "anomaly").order_by(AnalyticsModel.version)).unique().all()
    assert [bool(m.filename) for m in rows] == [False, False] + [True] * registry.KEEP_FILES and not (settings.model_dir / "anomaly_v1.joblib").exists()
    assert registry.retrain_stale(db)  # attrition and forecast were never trained
    assert registry.retrain_stale(db) == []  # everything is new now
    newest = registry.latest(db, "anomaly")
    newest.trained_at = datetime.now(timezone.utc) - timedelta(days=31)
    db.commit()
    assert registry.status(db, "anomaly")["stale"]
    assert [r["kind"] for r in registry.retrain_stale(db)] == ["anomaly"]


def test_only_one_training_at_a_time(db, auth_as, client):
    _, headers = auth_as(Role.ADMIN)
    assert registry._lock.acquire(blocking=False)
    try:
        res = client.post(f"{API}/analytics/models/train", json={"kind": "forecast"}, headers=headers)
        assert res.status_code == 409 and res.json()["code"] == "training_running"
    finally:
        registry._lock.release()


def test_daily_job_survives_a_failing_step(db, monkeypatch):
    calls = []
    monkeypatch.setattr(registry, "retrain_stale", lambda db: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(registry, "refresh_scores", lambda db: calls.append("scores"))
    monkeypatch.setattr(registry.utilization, "send_alerts", lambda db: calls.append("alerts"))
    registry.daily(db)
    assert calls == ["scores", "alerts"]


def test_failed_training_keeps_the_earlier_version(db, monkeypatch):
    history(db, today=date.today())
    _lower_minimums(db)
    assert registry.train(db, "anomaly")["ok"]
    db.commit()
    monkeypatch.setattr(anomalies, "train", lambda *a: 1 / 0)
    r = registry.train(db, "anomaly")
    assert not r["ok"] and r["code"] == "failed" and registry.latest(db, "anomaly").version == 1 and registry.load(db, "anomaly")


def test_failed_scoring_rolls_the_whole_training_back(db, monkeypatch):
    history(db, today=date.today())
    _lower_minimums(db)
    assert registry.train(db, "attrition")["ok"]
    kept = {s.employee_id: s.score for s in db.scalars(select(AttritionScore)).unique()}
    monkeypatch.setattr(attrition, "score", lambda *a: 1 / 0)
    r = registry.train(db, "attrition")
    db.expire_all()
    assert not r["ok"] and registry.latest(db, "attrition").version == 1 and registry.latest(db, "attrition").status == "active"
    assert {s.employee_id: s.score for s in db.scalars(select(AttritionScore)).unique()} == kept and kept


def test_stale_saved_forecasts_are_refitted(db):
    emps = history(db)
    trained = forecast.train(db, {"min_months": 18}, TODAY)
    later = D.add_months(TODAY, 1) + timedelta(days=10)
    out = forecast.compute(db, filters(end=later), 6, trained["payload"], 18, later)
    assert not out["saved_model"] and out["history"][-1]["label"] == D.label(D.month_start(TODAY)) and out["forecast"][0]["label"] == D.label(D.add_months(TODAY, 1))
    key = f"dept:{emps[1].department_id}"
    part = D.employees(db)
    part = part[part["department_id"] == emps[1].department_id]
    months = forecast.history_months(db, D.employees(db), TODAY)
    assert forecast.scope_for(trained["payload"], key, part, months)[1] is True
    assert forecast.scope_for(trained["payload"], key, part, forecast.history_months(db, D.employees(db), later))[1] is False


# =========================================================================================
# API: permissions and scope
# =========================================================================================
VIEW_PATHS = ["meta", "kpis", "overview", "forecast", "utilization", "turnaround"]
STAFF_PATHS = ["attrition", "costs", "models"]


def test_permissions_per_role(db, client, auth_as):
    boss = make_employee(db)
    _, admin = auth_as(Role.ADMIN)
    _, hr = auth_as(Role.HR)
    _, manager = auth_as(Role.MANAGER, boss)
    _, employee = auth_as(Role.EMPLOYEE, make_employee(db, manager=boss))
    for path in VIEW_PATHS:
        for headers, code in ((admin, 200), (hr, 200), (manager, 200), (employee, 403), ({}, 401)):
            res = client.get(f"{API}/analytics/{path}", headers=headers)
            assert res.status_code == code, (path, res.text)
    for path in STAFF_PATHS:
        for headers, code in ((admin, 200), (hr, 200), (manager, 403), (employee, 403), ({}, 401)):
            assert client.get(f"{API}/analytics/{path}", headers=headers).status_code == code, path
    for headers, code in ((admin, 200), (hr, 200), (manager, 403), (employee, 403), ({}, 401)):
        assert client.post(f"{API}/analytics/models/train", json={"kind": "anomaly"}, headers=headers).status_code == code
        assert client.put(f"{API}/settings/analytics", json={"retrain_days": 20}, headers=headers).status_code == code
        for kind in ("xlsx", "pdf"):
            assert client.get(f"{API}/analytics/export.{kind}?section=people", headers=headers).status_code == code
        assert client.get(f"{API}/analytics/attrition/1", headers=headers).status_code == (404 if code == 200 else code)
    assert client.get(f"{API}/settings/analytics", headers=manager).status_code == 200
    assert client.get(f"{API}/settings/analytics", headers=employee).status_code == 403


def test_attrition_stays_hidden_even_with_every_permission(db, client, auth_as):
    """The permission matrix can't open attrition risk to managers."""
    everything = ["view", "create", "update", "delete", "approve", "export", "view_sensitive"]
    replace_role_permissions(db, "manager", {"analytics": everything, "employees": ["view"]})
    db.commit()
    boss = make_employee(db)
    _, headers = auth_as(Role.MANAGER, boss)
    for path in ("attrition", f"attrition/{boss.id}", "export.xlsx?section=attrition", "export.pdf?section=attrition", "costs", "export.xlsx?section=costs"):
        assert client.get(f"{API}/analytics/{path}", headers=headers).status_code == 403, path
    body = client.get(f"{API}/analytics/overview", headers=headers).json()
    assert "attrition" not in body and "costs" not in body and "high_risk" not in body["kpis"] and "cost" not in body["kpis"]
    book = load_workbook(io.BytesIO(client.get(f"{API}/analytics/export.xlsx", headers=headers).content))
    assert not {"Attrition risk", "Cost by employee"} & set(book.sheetnames)


def test_costs_need_the_sensitive_data_permission(db, client, auth_as):
    replace_role_permissions(db, "hr", {"analytics": ["view", "export"], "employees": ["view"]})
    db.commit()
    _, headers = auth_as(Role.HR)
    assert client.get(f"{API}/analytics/costs", headers=headers).status_code == 403
    assert "cost" not in client.get(f"{API}/analytics/kpis", headers=headers).json()
    assert client.get(f"{API}/analytics/attrition", headers=headers).status_code == 200


def test_managers_see_only_their_reporting_line(db, client, auth_as):
    boss = make_employee(db, joining_date=date(2024, 1, 1))
    lead = make_employee(db, manager=boss, joining_date=date(2024, 1, 1))
    mine = make_employee(db, manager=lead, joining_date=date(2024, 1, 1))
    other = make_employee(db, joining_date=date(2024, 1, 1), department_id=lookup(db, Department, "ENG").id)
    for e in (mine, other):
        bill(db, e, "bench", date.today() - timedelta(days=50))
    db.commit()
    _, headers = auth_as(Role.MANAGER, boss)
    _, hr = auth_as(Role.HR)
    assert client.get(f"{API}/analytics/overview", headers=headers).json()["kpis"]["headcount"] == 3
    assert client.get(f"{API}/analytics/overview", headers=hr).json()["kpis"]["headcount"] == 4
    use = client.get(f"{API}/analytics/utilization", headers=headers).json()
    assert [b["id"] for b in use["bench"]] == [mine.id] and use["range"]["team_only"]
    assert client.get(f"{API}/analytics/meta", headers=headers).json()["team_only"] is True
    assert client.get(f"{API}/analytics/meta", headers=hr).json()["can"] == {"costs": True, "attrition": True, "update": True, "export": True}


def test_filters_and_bad_ranges(db, client, auth_as):
    eng = lookup(db, Department, "ENG")
    mum = lookup(db, Site, "MUM")
    make_employee(db, department_id=eng.id, site_id=mum.id, joining_date=date(2024, 1, 1))
    make_employee(db, department_id=lookup(db, Department, "FIN").id, joining_date=date(2024, 1, 1))
    _, h = auth_as(Role.HR)
    get = lambda q: client.get(f"{API}/analytics/overview?{q}", headers=h)  # noqa: E731
    assert get("").json()["kpis"]["headcount"] == 2
    assert get(f"department_id={eng.id}").json()["kpis"]["headcount"] == 1 and get(f"site_id={mum.id}").json()["kpis"]["headcount"] == 1
    assert get(f"department_id={eng.id}&site_id=9999").json()["kpis"]["headcount"] == 0
    body = get("date_from=2025-01-01&date_to=2025-03-31").json()
    assert body["labels"] == ["Jan 25", "Feb 25", "Mar 25"]
    assert get("date_from=2026-05-01&date_to=2026-04-01").status_code == 400 and get("date_from=nonsense").status_code == 422
    for months, code in ((3, 200), (12, 200), (2, 422), (13, 422)):
        assert client.get(f"{API}/analytics/forecast?months={months}", headers=h).status_code == code


def test_not_enough_data_messages(db, client, auth_as):
    make_employee(db, joining_date=date.today() - timedelta(days=70))
    _, h = auth_as(Role.ADMIN)
    a = client.get(f"{API}/analytics/attrition", headers=h).json()
    assert a["status"]["state"] == "not_enough_data" and "Not enough data" in a["status"]["message"]
    assert client.get(f"{API}/analytics/attrition/employees", headers=h).json()["items"] == []
    f = client.get(f"{API}/analytics/forecast", headers=h).json()
    assert f["status"] == "not_enough_data" and f["message"].startswith("Not enough data")
    c = client.get(f"{API}/analytics/costs", headers=h).json()
    assert c["has_data"] is False and c["anomaly_status"]["state"] == "not_enough_data"
    res = client.post(f"{API}/analytics/models/train", json={"kind": "all"}, headers=h).json()["results"]
    assert [r["ok"] for r in res] == [False, False, False]
    assert client.post(f"{API}/analytics/models/train", json={"kind": "other"}, headers=h).status_code == 422


def test_full_flow_over_the_api(db, client, auth_as):
    history(db, today=date.today())
    _lower_minimums(db)
    user, h = auth_as(Role.HR)
    res = client.post(f"{API}/analytics/models/train", json={"kind": "all"}, headers=h).json()["results"]
    assert all(r["ok"] for r in res), res
    models = client.get(f"{API}/analytics/models", headers=h).json()
    assert [m["state"] for m in models["models"]] == ["ready"] * 3 and len(models["history"]) == 3 and models["history"][0]["trained_by"] == user.full_name
    a = client.get(f"{API}/analytics/attrition", headers=h).json()
    s = a["summary"]
    assert s["scored"] == s["high"] + s["medium"] + s["low"] and a["importance"] and a["horizon_months"] == 6 and "employees" not in a
    people_page = client.get(f"{API}/analytics/attrition/employees?page_size=100", headers=h).json()
    scored = people_page["items"]
    assert people_page["total"] == s["scored"] == len(scored)
    assert [e["score"] for e in scored] == sorted((e["score"] for e in scored), reverse=True)
    top = scored[0]
    two = client.get(f"{API}/analytics/attrition/employees?page=2&page_size=2", headers=h).json()
    assert [e["id"] for e in two["items"]] == [e["id"] for e in scored[2:4]] and two["total"] == s["scored"]
    high = client.get(f"{API}/analytics/attrition/employees?band=high", headers=h).json()
    assert high["total"] == s["high"] and all(e["band"] == "high" for e in high["items"])
    by_name = client.get(f"{API}/analytics/attrition/employees", params={"search": top["code"].lower(), "sort": "name"}, headers=h).json()
    assert [e["id"] for e in by_name["items"]] == [top["id"]]
    d = client.get(f"{API}/analytics/attrition/{top['id']}", headers=h).json()
    assert d["score"] == top["score"] and len(d["factors"]) >= 3 and d["model_version"] == 1
    log = db.scalar(select(AuditLog).where(AuditLog.action == "view_sensitive", AuditLog.entity_type == "an_attrition_scores"))
    assert log.entity_id == str(top["id"]) and log.user_id == user.id
    f = client.get(f"{API}/analytics/forecast?months=9", headers=h).json()
    assert f["status"] == "ok" and len(f["forecast"]) == 9 and f["model"]["version"] == 1
    c = client.get(f"{API}/analytics/costs", headers=h).json()
    assert c["has_data"] and c["anomaly_status"]["state"] == "ready" and c["departments"] and "employees" not in c
    each = client.get(f"{API}/analytics/costs/employees?page_size=5&sort=total&order=asc", headers=h).json()
    assert len(each["items"]) == 5 < each["total"] and [e["total"] for e in each["items"]] == sorted(e["total"] for e in each["items"])
    o = client.get(f"{API}/analytics/overview", headers=h).json()
    assert o["attrition"]["scored"] == s["scored"] and o["forecast"]["status"] == "ok" and o["kpis"]["high_risk"] == s["high"] and o["kpis"]["cost"] == c["latest"]["total"]
    # thresholds apply at once
    client.put(f"{API}/settings/analytics", json={"attrition": {"medium_percent": 1, "high_percent": 2}}, headers=h)
    assert client.get(f"{API}/analytics/attrition", headers=h).json()["summary"]["high"] > s["high"]


# =========================================================================================
# Exports and settings
# =========================================================================================
def test_excel_and_pdf_export(db, client, auth_as):
    history(db, today=date.today())
    _lower_minimums(db)
    evil = db.scalar(select(Employee).where(Employee.status == "active").order_by(Employee.id))
    evil.first_name = "=HYPERLINK(1)"
    bill(db, evil, "bench", date.today() - timedelta(days=40))
    db.commit()
    registry.train_all(db)
    db.commit()
    _, h = auth_as(Role.HR)
    res = client.get(f"{API}/analytics/export.xlsx?date_from=2026-01-01", headers=h)
    assert res.status_code == 200 and "attachment" in res.headers["content-disposition"] and res.headers["cache-control"] == "no-store"
    book = load_workbook(io.BytesIO(res.content))
    assert {"Summary", "Headcount by month", "Attrition risk", "Forecast", "Utilization by month", "Cost by employee", "Turnaround against target"} <= set(book.sheetnames)
    sheet = book["Attrition risk"]
    names = [c.value for c in sheet["B"][1:]]
    assert any(n.startswith("'=HYPERLINK") for n in names) and not any(str(n).startswith("=") for n in names)
    assert sheet["A1"].font.bold and sheet.freeze_panes == "A2"
    assert all(c.data_type != "f" for ws in book for row in ws.iter_rows() for c in row)
    pdf = client.get(f"{API}/analytics/export.pdf", headers=h)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and len(pdf.content) > 5_000
    ahead = load_workbook(io.BytesIO(client.get(f"{API}/analytics/export.xlsx?section=forecast&months=12", headers=h).content))
    assert ahead["Forecast"].max_row == 13 and client.get(f"{API}/analytics/export.xlsx?months=2", headers=h).status_code == 422
    one = load_workbook(io.BytesIO(client.get(f"{API}/analytics/export.xlsx?section=turnaround", headers=h).content))
    assert one.sheetnames[:2] == ["Summary", "Turnaround against target"] and "Cost by month" not in one.sheetnames
    assert client.get(f"{API}/analytics/export.xlsx?section=nothing", headers=h).status_code == 400
    logs = db.scalars(select(AuditLog).where(AuditLog.action == "export", AuditLog.entity_type == "analytics")).all()
    assert len(logs) == 4 and logs[0].new_values["sections"] == list(export.SECTIONS)


def test_export_without_data_still_works(db):
    f = D.make_filters(None, None, None, None, None)
    report = export.build(db, f, overview.Access(True, True), None, export.allowed_sections(overview.Access(True, True)))
    assert export.to_xlsx(report)[:2] == b"PK" and export.to_pdf(report).startswith(b"%PDF")
    assert export.allowed_sections(overview.Access(False, False)) == ["people", "forecast", "utilization", "turnaround"]
    assert export._indian(12345678) == "1,23,45,678" and export._indian(-950) == "-950" and export.text_value(None, "inr") == "-" and export.safe("=1+1") == "'=1+1" and export.safe(-5) == -5


def test_settings_validation(db, client, auth_as):
    _, h = auth_as(Role.HR)
    put = lambda body: client.put(f"{API}/settings/analytics", json=body, headers=h)  # noqa: E731
    ok = put({"targets": {"approvals": 2.5}, "utilization": {"low_percent": 80}, "retrain_days": 14})
    assert ok.status_code == 200
    s = ok.json()["settings"]
    assert s["targets"]["approvals"] == 2.5 and s["targets"]["hiring"] == 45 and s["utilization"]["low_percent"] == 80 and s["retrain_days"] == 14 and s["attrition"]["min_rows"] == 300
    for bad in ({"attrition": {"medium_percent": 40, "high_percent": 30}}, {"targets": {"hiring": 0}}, {"forecast": {"min_months": 3}}, {"attrition": {"min_exits": 7.5}},
                {"retrain_days": 0}, {"utilization": {"low_percent": 150}}):
        assert put(bad).status_code == 400, bad
    assert put({"targets": {"hiring": "soon"}}).status_code == 422
    assert put({"targets": {"unknown": 5}}).json()["settings"]["targets"].get("unknown") is None
    assert cfg.get(db)["targets"]["hiring"] == 45  # nothing from the rejected requests was saved


def test_designation_changes_are_kept_as_history(db, client, auth_as):
    _, h = auth_as(Role.HR)
    se, sse = lookup(db, Designation, "SE"), lookup(db, Designation, "SSE")
    e = make_employee(db, designation_id=se.id)
    new = make_employee(db)
    patch = lambda emp, body: client.patch(f"{API}/employees/{emp.id}", json=body, headers=h)  # noqa: E731
    assert patch(e, {"designation_id": sse.id}).status_code == 200 and patch(e, {"designation_id": sse.id}).status_code == 200 and patch(e, {"phone": "+91 9820011111"}).status_code == 200
    assert patch(new, {"designation_id": se.id}).status_code == 200  # the first designation is not a change
    rows = db.scalars(select(RoleChange)).all()
    assert [(r.employee_id, r.from_designation_id, r.to_designation_id, r.effective_date) for r in rows] == [(e.id, se.id, sse.id, date.today())]


# =========================================================================================
# Demo data
# =========================================================================================
def test_demo_history_is_idempotent_and_every_model_can_train(db):
    from scripts.seed import seed_analytics_demo, seed_demo

    seed_demo(db, 40)
    seed_analytics_demo(db)
    db.commit()
    count = lambda m: db.scalar(select(func.count()).select_from(m))  # noqa: E731
    tables = (Employee, PayrollRun, Payslip, ExitCase, Appraisal, BillableStatus, RoleChange, SurveyResponse, Application, Onboarding, ApprovalRequest, Grievance)
    before = {m.__tablename__: count(m) for m in tables}
    assert before["pay_runs"] == 24 and before["ex_cases"] == 26 and all(before.values())
    seed_analytics_demo(db)
    db.commit()
    assert {m.__tablename__: count(m) for m in tables} == before
    for kind in registry.KINDS:
        assert registry.requirements(db, kind)["ok"], (kind, registry.requirements(db, kind))
    results = registry.train_all(db)
    assert all(r["ok"] for r in results), results
    assert results[0]["accuracy"] > 0.65
