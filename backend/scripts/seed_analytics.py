"""
Two years of demo history for Analytics (called by scripts.seed): former employees and their exits, payroll, utilization, ratings,
engagement, promotions, trainings, hiring, onboarding, approvals and grievances.

Dates are relative to today, so every model can train whenever it is run. Idempotent: skipped when EMP2001 exists.
Existing records are left alone, except a few demo records that were created in one go (last year's appraisals, one hire, one
onboarding): they get realistic dates.
"""
from __future__ import annotations

import calendar
import io
import random
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import (
    Application, ApplicationStageHistory, Appraisal, AppraisalCycle, ApprovalRequest, ApprovalStep, ApprovalWorkflow, BillableStatus, Candidate, Department,
    Designation, Employee, EmployeeStatus, ExitCase, ExitInterview, ExitStatus, Grievance, GrievanceExample, InductionAttendance, InductionSession, Job,
    KpiDefinition, Onboarding, PayProfile, PayrollRun, Payslip, Project, RoleChange, RunStatus, Site, Survey, SurveyQuestion, SurveyResponse, TaskCategory,
    Training, TrainingNomination, User,
)
from app.models.recruitment import JobStatus, Stage

MONTHS = 24
FORMER = 26
FIRST_CODE = 2001
DELIVERY = ("ENG", "OPS", "SUP")  # departments with billable work
ROLES = [("ENG", "SE", 600_000, 1_100_000), ("ENG", "SSE", 1_100_000, 1_900_000), ("OPS", "OPE", 360_000, 700_000), ("SUP", "SPA", 320_000, 560_000),
         ("SAL", "SLE", 450_000, 900_000), ("FIN", "ACC", 450_000, 850_000), ("HR", "HRE", 420_000, 700_000)]
ROLE_WEIGHTS = [8, 5, 5, 6, 5, 2, 1]
PROMOTED_FROM = {"SSE": "SE", "TL": "SSE", "EM": "TL", "HRM": "HRE"}
REASONS = ["better_pay", "better_pay", "better_pay", "career_growth", "career_growth", "workload", "work_life", "manager", "relocation", "higher_studies"]


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, 1)


def month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def at(d: date, hour: int = 10) -> datetime:
    return datetime.combine(d, time(hour, 0), timezone.utc)


def seed_analytics_demo(db: Session) -> None:
    from scripts.seed import FIRST, LAST, _salary

    if db.scalar(select(Employee.id).where(Employee.employee_code == f"EMP{FIRST_CODE}")):
        print("Analytics demo history already present - skipping.")
        return
    users = {u.email: u for u in db.scalars(select(User))}
    hr, admin = users.get("hr@example.com"), users.get("admin@example.com")
    boss = db.scalar(select(Employee).where(Employee.email == "manager@example.com"))
    if not (hr and admin and boss):
        print("Demo users missing - skipping analytics demo history.")
        return
    rng = random.Random(77)
    today = date.today()
    this_month = today.replace(day=1)
    months = [add_months(this_month, -k) for k in range(MONTHS, 0, -1)]
    run_months = sorted(date(r.year, r.month, 1) for r in db.scalars(select(PayrollRun)).unique())
    history = [m for m in months if not run_months or m < run_months[0]]
    ctx = SimpleNamespace(db=db, rng=rng, today=today, months=months, history=history, hr=hr, admin=admin, users=users,
                          depts={d.code: d for d in db.scalars(select(Department))}, desigs={d.code: d for d in db.scalars(select(Designation))},
                          sites=list(db.scalars(select(Site).order_by(Site.id))), projects={p.code: p for p in db.scalars(select(Project))})
    logins = {u.employee_id for u in users.values() if u.employee_id}
    current = [e for e in db.scalars(select(Employee).where(Employee.status != EmployeeStatus.EXITED).order_by(Employee.employee_code)).unique()]
    leads = [e for e in current if e.id in logins and e.designation and e.designation.code == "TL"] or [boss]

    former = _former_employees(ctx, boss, leads, FIRST, LAST, _salary)
    ctx.former = former
    # Latent profile: people at risk have few raises, more absence and overtime, lower ratings and engagement, more bench time.
    ctx.risk = {e.id: (f["end"], f["risk"]) for e, f in former}
    active = [e for e in current if e.status == EmployeeStatus.ACTIVE and e.id not in logins and e.joining_date < add_months(this_month, -9)]
    for e in rng.sample(active, min(8, len(active))):
        ctx.risk[e.id] = (today, True)
    for e in current:
        if e.status == EmployeeStatus.NOTICE:
            ctx.risk[e.id] = (today, True)
    # People who had already left in the earlier demo data get their history too.
    gone = [e for e in db.scalars(select(Employee).where(Employee.status == EmployeeStatus.EXITED, Employee.exit_date.is_not(None))).unique()
            if e.id not in {x.id for x, _ in former}]
    resigned = dict(db.execute(select(ExitCase.employee_id, ExitCase.resignation_date).where(ExitCase.kind == "resignation")).all())
    for e in gone:
        ctx.risk[e.id] = (resigned.get(e.id, e.exit_date), e.id in resigned)
    ctx.people = [e for e, _ in former] + gone + current
    ctx.left = {e.id: e.exit_date for e in [*(x for x, _ in former), *gone]}

    runs = _payroll(ctx)
    _ratings(ctx)
    _engagement(ctx)
    _promotions_and_trainings(ctx)
    _utilization(ctx)
    hires = _hiring_and_onboarding(ctx)
    _approvals(ctx)
    _grievances(ctx)
    _backdate_demo_hire(ctx)
    db.flush()
    print(f"Seeded analytics history: {len(former)} former employees, {runs} payroll runs, {hires} hires.")


def _at_risk(ctx, e: Employee, day: date, window: int = 270) -> bool:
    """Is this person in the months before leaving (or before today for those at risk now)?"""
    end, risk = ctx.risk.get(e.id, (None, False))
    return bool(risk and end and end - timedelta(days=window) <= day <= end)


# =========================================================================================
# Former employees and their exits
# =========================================================================================
def _former_employees(ctx, boss: Employee, leads: list[Employee], first, last, salary) -> list[tuple[Employee, dict]]:
    from app.services import exits as ex

    db, rng = ctx.db, ctx.rng
    usable = ctx.history[2:] or ctx.months[2:-3]
    recent = ctx.months[-11]
    weights = [(3 if m.month in (4, 5, 6, 7) else 2) * (0.45 if m >= recent else 1) for m in usable]  # more exits after the April increments, fewer lately
    out = []
    for n in range(FORMER):
        dept, desig, lo, hi = rng.choices(ROLES, ROLE_WEIGHTS)[0]
        exit_month = rng.choices(usable, weights)[0]
        exit_date = exit_month.replace(day=rng.randint(3, 28))
        tenure = rng.choice([rng.randint(170, 330), rng.randint(170, 330), rng.randint(200, 420), rng.randint(330, 640), rng.randint(720, 1900)])
        involuntary = n % 8 == 7
        risk = not involuntary and rng.random() < 0.74
        notice = rng.choice([30, 45, 60])
        f, l = rng.choice(first), rng.choice(last)
        code = f"EMP{FIRST_CODE + n}"
        ctc = round(rng.randint(lo, hi) * (0.82 if risk else 1.0), -3)
        e = Employee(employee_code=code, first_name=f, last_name=l, email=f"{f.lower()}.{l.lower()}.{FIRST_CODE + n}@example.com", gender=rng.choice(["male", "female"]),
                     department=ctx.depts[dept], designation=ctx.desigs[desig], site=rng.choice(ctx.sites), project=rng.choice(list(ctx.projects.values())),
                     manager=boss if dept in ("ENG", "HR") or rng.random() < 0.3 else rng.choice(leads), joining_date=exit_date - timedelta(days=tenure),
                     exit_date=exit_date, status=EmployeeStatus.EXITED, salary_structure=salary(ctc))
        db.add(e)
        db.flush()
        resigned = exit_date - timedelta(days=notice)
        kind = "resignation" if not involuntary else rng.choice(["termination", "contract_end", "retirement"])
        case = ExitCase(employee=e, kind=kind, reason="Pursuing a new opportunity." if kind == "resignation" else "", resignation_date=resigned, notice_days=notice,
                        policy_last_day=exit_date, last_working_day=exit_date, notice_waived=True, status=ExitStatus.COMPLETED, created_by_id=ctx.hr.id,
                        completed_at=at(min(exit_date + timedelta(days=12), ctx.today)), created_at=at(resigned))
        db.add(case)
        ex.log(case, f"{ex.KINDS[kind]} submitted", at=at(resigned), icon="file-pen-line")
        ex.log(case, "Settlement approved", "Employee marked as exited.", tone="success", icon="circle-check", at=at(min(exit_date + timedelta(days=12), ctx.today)))
        if kind == "resignation" and rng.random() < 0.85:
            primary = rng.choice(REASONS)
            y, m, _ = ex.service_length(e.joining_date, exit_date)
            case.interview = ExitInterview(
                primary_reason=primary, reasons=[primary], ratings={t: rng.randint(2, 4) if risk else rng.randint(3, 5) for t in ex.RATING_TOPICS},
                would_recommend=rng.random() < (0.45 if risk else 0.8), would_rejoin=rng.random() < 0.5, liked="Good colleagues and learning.",
                improve=rng.choice(["Pay closer to the market.", "Clearer growth path.", "More predictable hours."]), comments="", conducted_on=exit_date - timedelta(days=2),
                submitted_by_id=ctx.hr.id, exit_kind=kind, tenure_months=y * 12 + m, department_id=e.department_id, designation_id=e.designation_id,
                site_id=e.site_id, manager_id=e.manager_id)
        out.append((e, {"end": resigned if kind == "resignation" else exit_date, "risk": risk}))
    db.flush()
    return out


# =========================================================================================
# Payroll: one locked run per month, with yearly increments, loss of pay, overtime and a few unusual payslips
# =========================================================================================
def _base_components(ctx) -> dict[int, dict]:
    """Latest known monthly components: the earliest existing payslip (what was really paid), else the salary structure."""
    from app.services.payroll.payroll import COMPONENTS, monthly_structure, rules_for

    db = ctx.db
    split = rules_for(db, ctx.months[-1].year, ctx.months[-1].month)["payroll"]["fallback_split"]
    first: dict[int, Payslip] = {}
    for s, _ in db.execute(select(Payslip, PayrollRun).join(PayrollRun, Payslip.run_id == PayrollRun.id).order_by(PayrollRun.year, PayrollRun.month)).unique():
        if s.paid_days >= 15:
            first.setdefault(s.employee_id, s)
    out = {}
    for e in ctx.people:
        s = first.get(e.id)
        comps = {k: s.earnings.get(k, 0) * s.days_in_month / s.paid_days for k in COMPONENTS} if s else monthly_structure(e, split)[0]
        if sum(comps.values()) > 0:
            out[e.id] = comps
    return out


def _payroll(ctx) -> int:
    from app.services.payroll.payroll import employee_month, rules_for

    db, rng = ctx.db, ctx.rng
    base = _base_components(ctx)
    profiles = {p.employee_id: p for p in db.scalars(select(PayProfile)).unique()}
    last = add_months(ctx.today.replace(day=1), 0)
    raises: dict[int, list[tuple[date, float]]] = defaultdict(list)
    for e in ctx.people:
        for year in range(ctx.months[0].year, last.year + 1):
            april = date(year, 4, 1)
            if not (ctx.months[0] < april <= last) or e.joining_date > add_months(april, -6):
                continue
            risk = ctx.risk.get(e.id, (None, False))[1]
            percent = rng.choice([0, 0, 0, 2, 3]) if risk else rng.choice([0, 6, 7, 8, 9, 10, 12])
            if percent:
                raises[e.id].append((april, percent / 100))
    sales = ctx.depts["SAL"].id
    incentive_month = ctx.history[-6] if len(ctx.history) >= 8 else None  # a one-off sales incentive: the department anomaly
    odd = {}  # unusual payslips in the last year of history
    candidates = [e for e in ctx.people if e.id in base and e.id not in ctx.risk]
    for kind, back in (("overtime", 3), ("arrears", 5), ("reimbursement", 7), ("double", 9)):
        if len(ctx.history) > back + 2 and candidates:
            m = ctx.history[-back]
            pool = [e for e in candidates if e.joining_date < add_months(m, -6) and e.id not in {x for x, _ in odd}]
            if pool:
                odd[(rng.choice(pool).id, m)] = kind
    count = 0
    for m in ctx.history:
        end = month_end(m)
        rules = rules_for(db, m.year, m.month)
        paid_on = at(min(add_months(m, 1) + timedelta(days=2), ctx.today))
        run = PayrollRun(year=m.year, month=m.month, status=RunStatus.LOCKED, created_by_id=ctx.hr.id, reviewed_by_id=ctx.hr.id, reviewed_at=paid_on,
                         locked_by_id=ctx.admin.id, locked_at=paid_on, computed_at=paid_on, created_at=paid_on, settings_used={**rules, "imported": True})
        db.add(run)
        totals: dict[str, float] = defaultdict(float)
        for e in ctx.people:
            left = ctx.left.get(e.id)
            if e.id not in base or e.joining_date > end or (left and left < m):
                continue
            factor = 1.0
            for when, percent in raises[e.id]:
                if when > m:
                    factor /= 1 + percent
            comps = {k: round(v * factor) for k, v in base[e.id].items()}
            risky = _at_risk(ctx, e, end)
            lop = rng.choice([0, 0, 0.5, 1, 2, 3]) if risky else rng.choice([0, 0, 0, 0, 0.5, 1, 1, 2])
            dept = e.department.code if e.department else ""
            ot = rng.choice([0, 0, 4, 8, 14]) if risky and dept in DELIVERY else rng.choice([0, 0, 0, 0, 2, 4]) if dept in DELIVERY else 0
            claims = [SimpleNamespace(amount_approved=float(rng.choice([450, 800, 1200, 2400])))] if rng.random() < 0.15 else []
            kind = odd.get((e.id, m))
            if kind == "overtime":
                ot += 95
            elif kind == "arrears":
                comps["other_allowances"] += round(sum(comps.values()) * 0.8)
            elif kind == "reimbursement":
                claims = [SimpleNamespace(amount_approved=float(round(sum(comps.values()) * 0.7, -2)))]
            elif kind == "double":
                comps = {k: v * 2 for k, v in comps.items()}
            if incentive_month and m == incentive_month and e.department_id == sales:
                comps["other_allowances"] += round(sum(comps.values()) * 0.6)
            person = SimpleNamespace(salary_structure=comps, joining_date=e.joining_date, exit_date=left, site=e.site)
            r = employee_month(db, person, m.year, m.month, rules, profiles.get(e.id), claims, int(ot * 60), [], lop)
            r["notes"] = ["Imported history"]
            run.payslips.append(Payslip(employee_id=e.id, **r))
            totals["employees"] += 1
            totals["gross"] += r["gross"]
            totals["reimbursements"] += r["earnings"]["reimbursements"]
            totals["net_pay"] += r["net_pay"]
            totals["pf_employee"] += r["deductions"]["pf"]
            totals["pf_employer"] += r["employer"]["eps"] + r["employer"]["epf_diff"]
            totals["edli_admin"] += r["employer"]["edli"] + r["employer"]["pf_admin"]
            totals["esic_employee"] += r["deductions"]["esic"]
            totals["esic_employer"] += r["employer"]["esic"]
            totals["pt"] += r["deductions"]["pt"]
            totals["lop_days"] += r["lop_days"]
        run.totals = {k: round(v, 2) for k, v in totals.items()}
        count += 1
    db.flush()
    return count


# =========================================================================================
# Ratings
# =========================================================================================
def _ratings(ctx) -> None:
    from app.services import relations as rel

    db, rng, y = ctx.db, ctx.rng, ctx.today.year
    kpis: dict[int, list[dict]] = defaultdict(list)
    for k in db.scalars(select(KpiDefinition)).unique():
        kpis[k.designation_id].append({"id": k.id, "name": k.name, "target": k.target, "weight": k.weight})

    def review(cycle: AppraisalCycle, e: Employee, day: date) -> None:
        base = rng.gauss(3.2, 0.45) if _at_risk(ctx, e, day, 400) else rng.gauss(3.9, 0.45)
        value = lambda: min(5.0, max(1.5, round((base + rng.uniform(-0.3, 0.3)) * 2) / 2))  # noqa: E731
        items = kpis.get(e.designation_id, [])
        scores = {str(k["id"]): value() for k in items}
        comp = {c: value() for c in rel.DEFAULT_COMPETENCIES}
        r = rel.rate(items, scores, scores, comp, cycle.weights, cycle.bands)
        cycle.appraisals.append(Appraisal(employee_id=e.id, reviewer_employee_id=e.manager_id, kpis=items, status="completed", self_scores=scores, manager_scores=scores,
                                          competency_scores=comp, score=r["score"], rating=r["rating"], breakdown=r, self_comments="", manager_comments="",
                                          self_submitted_at=at(day - timedelta(days=7)), manager_submitted_at=at(day)))

    def employed(e: Employee, start: date, day: date) -> bool:
        left = ctx.left.get(e.id)
        return e.joining_date <= start + timedelta(days=90) and (left is None or left > day)

    for name, start, end, day in ((f"Annual review {y - 2}", date(y - 2, 1, 1), date(y - 2, 12, 31), date(y - 1, 1, 20)),
                                  (f"Mid-year review {y - 1}", date(y - 1, 1, 1), date(y - 1, 6, 30), date(y - 1, 7, 20))):
        if day >= ctx.today or db.scalar(select(AppraisalCycle.id).where(AppraisalCycle.name == name)):
            continue
        cycle = AppraisalCycle(name=name, period_start=start, period_end=end, status="closed", weights=dict(rel.DEFAULT_WEIGHTS), bands=list(rel.DEFAULT_BANDS),
                               competencies=list(rel.DEFAULT_COMPETENCIES), created_by_id=ctx.hr.id)
        db.add(cycle)
        for e in ctx.people:
            if employed(e, end - timedelta(days=90), day):
                review(cycle, e, day)
    # Last year's demo cycle: realistic submission dates, and the people who have left since.
    cycle = db.scalar(select(AppraisalCycle).where(AppraisalCycle.name == f"Annual review {y - 1}"))
    day = min(date(y, 1, 20), ctx.today - timedelta(days=1))
    if cycle:
        have = {a.employee_id for a in cycle.appraisals}
        for a in cycle.appraisals:
            if a.manager_comments == "Solid year.":  # written by scripts.seed
                a.self_submitted_at, a.manager_submitted_at = at(day - timedelta(days=7)), at(day)
                if ctx.risk.get(a.employee_id, (None, False))[1] and a.score and a.score > 3.4:
                    a.score = round(a.score - 0.8, 2)
                    a.rating = next(b for b in sorted(cycle.bands, key=lambda b: -b["min"]) if a.score >= b["min"])["label"]
        for e, _ in ctx.former:
            if e.id not in have and employed(e, date(y - 1, 10, 1), day):
                review(cycle, e, day)
    db.flush()


# =========================================================================================
# Engagement (named check-ins), promotions, trainings
# =========================================================================================
def _engagement(ctx) -> None:
    from app.services import relations as rel

    db, rng, y = ctx.db, ctx.rng, ctx.today.year
    for title, day in ((f"Engagement check-in H2 {y - 2}", date(y - 2, 12, 10)), (f"Engagement check-in H1 {y - 1}", date(y - 1, 6, 12)),
                       (f"Engagement check-in H2 {y - 1}", date(y - 1, 12, 10)), (f"Engagement check-in H1 {y}", date(y, 6, 12)),
                       (f"Engagement check-in H2 {y}", date(y, 11, 18))):
        if day >= ctx.today or day < ctx.months[0]:
            continue
        s = Survey(title=title, description="Four short questions, linked to your name.", anonymous=False, status="closed", closes_on=day + timedelta(days=10),
                   created_by_id=ctx.hr.id, created_at=at(day - timedelta(days=7)))
        for i, text in enumerate(("I see a future for myself here", "My work is recognised", "My workload is reasonable", "I would recommend the company")):
            s.questions.append(SurveyQuestion(position=i, text=text, kind="rating", options=[], required=True))
        db.add(s)
        db.flush()
        for e in ctx.people:
            left = ctx.left.get(e.id)
            if e.joining_date > day or (left and left <= day) or rng.random() > 0.85:
                continue
            mean = rng.gauss(2.9, 0.7) if _at_risk(ctx, e, day, 330) else rng.gauss(3.8, 0.6)
            db.add(SurveyResponse(survey_id=s.id, employee_id=e.id, respondent_key=rel.private_key("survey", 10_000 + e.id, s.id), department_id=e.department_id,
                                  answers={str(q.id): min(5, max(1, round(mean + rng.uniform(-0.6, 0.6)))) for q in s.questions}, sentiment={},
                                  submitted_at=at(day + timedelta(days=rng.randint(0, 6)))))
    db.flush()


def _promotions_and_trainings(ctx) -> None:
    db, rng = ctx.db, ctx.rng
    for e in ctx.people:
        code = e.designation.code if e.designation else None
        chance = 0.06 if ctx.risk.get(e.id, (None, False))[1] else 0.42
        before = ctx.desigs.get(PROMOTED_FROM.get(code or "", ""))
        end = ctx.left.get(e.id) or ctx.today
        first = max(e.joining_date + timedelta(days=200), ctx.months[0])
        if rng.random() < chance and first < end - timedelta(days=60):
            day = first + timedelta(days=rng.randint(0, (end - timedelta(days=60) - first).days))
            db.add(RoleChange(employee_id=e.id, from_designation_id=before.id if before else e.designation_id, to_designation_id=e.designation_id, effective_date=day,
                              created_by_id=ctx.hr.id))
    for k, title in enumerate(("Customer communication", "Secure coding basics", "Advanced spreadsheets", "Leading small teams", "Incident management")):
        day = ctx.months[3 + k * 4] + timedelta(days=11)
        t = Training(title=f"{title} ({day.strftime('%b %Y')})", description="", trainer="Internal academy", starts_at=at(day, 5), ends_at=at(day, 11),
                     location="Mumbai HQ, Training room 1", capacity=20, status="completed", created_by_id=ctx.hr.id)
        pool = [e for e in ctx.people if e.joining_date < day and (ctx.left.get(e.id) or ctx.today) > day]
        for e in rng.sample(pool, min(14, len(pool))):
            if _at_risk(ctx, e, day, 300) and rng.random() < 0.6:
                continue
            pre = rng.randint(35, 65)
            t.nominations.append(TrainingNomination(employee_id=e.id, nominated_by_id=ctx.hr.id, status="attended", pre_score=pre, post_score=min(100, pre + rng.randint(0, 30)),
                                                    feedback_rating=rng.randint(3, 5)))
        db.add(t)
    db.flush()


# =========================================================================================
# Utilization
# =========================================================================================
def _utilization(ctx) -> None:
    db, rng = ctx.db, ctx.rng
    existing: dict[int, date] = {}
    for b in db.scalars(select(BillableStatus).order_by(BillableStatus.start_date)).unique():
        existing[b.employee_id] = min(existing.get(b.employee_id, b.start_date), b.start_date)
    clients = [p for code, p in ctx.projects.items() if code != "INT"]
    for e in ctx.people:
        dept = e.department.code if e.department else ""
        if dept not in DELIVERY:
            continue
        left = ctx.left.get(e.id)
        day = max(e.joining_date, ctx.months[0])
        stop = existing[e.id] - timedelta(days=1) if e.id in existing else left  # None = runs until today
        limit = stop or ctx.today
        billable = {"ENG": 0.92, "SUP": 0.88, "OPS": 0.7}[dept]
        status = "billable" if rng.random() < billable else "bench"
        while day <= limit:
            risky = _at_risk(ctx, e, day, 300)
            length = rng.randint(80, 240) if status == "billable" and not risky else rng.randint(45, 110) if status == "billable" else rng.randint(25, 70) if risky else rng.randint(30, 75) if dept == "OPS" else rng.randint(10, 40)
            end = day + timedelta(days=length - 1)
            final = end >= limit
            db.add(BillableStatus(employee_id=e.id, status=status, project_id=rng.choice(clients).id if status == "billable" else None, start_date=day,
                                  end_date=(stop if stop else None) if final else end, note=""))
            if final:
                break
            day = end + timedelta(days=1)
            status = "bench" if status == "billable" and rng.random() < (0.75 if _at_risk(ctx, e, day, 300) else 0.75 if dept == "OPS" else 0.4) else "billable"
    db.flush()


# =========================================================================================
# Hiring and onboarding (turnaround)
# =========================================================================================
def _hiring_and_onboarding(ctx) -> int:
    from scripts.seed import _demo_pdf

    from app.services.onboarding import workflow

    db, rng = ctx.db, ctx.rng
    used = {o for o in db.scalars(select(Onboarding.employee_id).where(Onboarding.employee_id.is_not(None)))}
    names = set(db.scalars(select(Candidate.full_name)))  # the same name twice in the candidate list would be confusing
    recent = sorted((e for e in ctx.people if ctx.months[2] <= e.joining_date <= ctx.today - timedelta(days=25) and e.id not in used and e.department_id
                     and e.full_name not in names), key=lambda e: e.joining_date)
    hires = recent[-26:]
    by_dept: dict[int, list[Employee]] = defaultdict(list)
    for e in hires:
        by_dept[e.department_id].append(e)
    applied: dict[int, date] = {}
    apps: dict[int, Application] = {}
    n = 0
    for dept_id, group in by_dept.items():
        for i in range(0, len(group), 2):
            pair = group[i:i + 2]
            n += 1
            for e in pair:
                applied[e.id] = e.joining_date - timedelta(days=rng.randint(28, 78))
            opened = min(applied[e.id] for e in pair) - timedelta(days=rng.randint(3, 14))
            job = Job(code=f"JOB-H{n:02d}", title=pair[0].designation.name if pair[0].designation else "Executive", department_id=dept_id, location="Mumbai", openings=len(pair),
                      status=JobStatus.CLOSED, hiring_manager_id=ctx.users["manager@example.com"].id, created_by_id=ctx.hr.id, created_at=at(opened),
                      description="Closed requisition (demo history).")
            db.add(job)
            db.flush()
            for e in pair:
                c = Candidate(full_name=e.full_name, email=f"candidate.{e.employee_code.lower()}@example.com", phone=f"9{rng.randint(100000000, 999999999)}", location="Mumbai",
                              current_title=job.title, source=rng.choice(["job_portal", "referral", "vendor"]), created_by_id=ctx.hr.id, created_at=at(applied[e.id]))
                db.add(c)
                db.flush()
                a = Application(job_id=job.id, candidate_id=c.id, stage=Stage.JOINED, shortlisted=True, created_at=at(applied[e.id]), stage_changed_at=at(e.joining_date))
                db.add(a)
                db.flush()
                gap = (e.joining_date - applied[e.id]).days
                cuts = [0.12, 0.35, 0.6]
                path = [(None, "applied", applied[e.id])] + [(frm, to, applied[e.id] + timedelta(days=int(gap * c_))) for (frm, to), c_ in
                                                             zip((("applied", "screened"), ("screened", "interview"), ("interview", "offer")), cuts)] + [("offer", "joined", e.joining_date)]
                for frm, to, day in path:
                    db.add(ApplicationStageHistory(application_id=a.id, from_stage=frm, to_stage=to, changed_by_id=ctx.hr.id, changed_at=at(day)))
                apps[e.id] = a
    session = InductionSession(title="Welcome to the company (history)", description="Induction of earlier joiners.", starts_at=at(ctx.today - timedelta(days=40), 5),
                               ends_at=at(ctx.today - timedelta(days=40), 7), location="Mumbai HQ, Training room 1", facilitator_id=ctx.hr.id,
                               ics_uid="demo-induction-history@hrms", created_by_id=ctx.hr.id)
    db.add(session)
    db.flush()
    for e in hires[-14:]:
        done = min(e.joining_date + timedelta(days=rng.choice([2, 4, 5, 7, 9, 12, 20])), ctx.today - timedelta(days=1))
        onb = Onboarding(application_id=apps[e.id].id, candidate_id=apps[e.id].candidate_id, full_name=e.full_name, email=f"candidate.{e.employee_code.lower()}@example.com",
                         designation=e.designation.name if e.designation else "Executive", department_id=e.department_id, joining_date=e.joining_date,
                         requires_experience_letter=False, tech_result="passed", project_id=e.project_id, site_id=e.site_id, manager_id=e.manager_id, employee_id=e.id,
                         status="in_progress", created_by_id=ctx.hr.id, created_at=at(e.joining_date - timedelta(days=rng.randint(4, 14))))
        workflow.add_default_tasks(onb)
        for t in onb.tasks:
            t.status, t.done_by_id, t.done_at = "done", ctx.hr.id, at(e.joining_date)
            if t.category == TaskCategory.IT:
                t.notes = "Done"
        db.add(onb)
        db.flush()
        for doc_type in ("aadhaar", "pan", "education_certificate"):
            doc = workflow.add_document(db, onb, stream=io.BytesIO(_demo_pdf([doc_type.replace("_", " ").title(), e.full_name])), filename=f"{doc_type}.pdf", doc_type=doc_type, actor=ctx.hr)
            workflow.review_document(doc, "verified", None, ctx.hr)
        onb.attendance.append(InductionAttendance(session_id=session.id, attended=True, marked_at=utcnow(), marked_by_id=ctx.hr.id))
        onb.status, onb.completed_at = "completed", at(done)
    db.flush()
    return len(hires)


# =========================================================================================
# Approvals and grievances (turnaround)
# =========================================================================================
def _approvals(ctx) -> None:
    db, rng = ctx.db, ctx.rng
    flows = {w.code: w for w in db.scalars(select(ApprovalWorkflow))}
    people = [u for u in ctx.users.values() if u.employee_id and u.role in ("employee", "manager")] or [ctx.hr]
    titles = {"leave_request": "Casual leave", "reimbursement": "Reimbursement: internet", "travel_claim": "Travel claim: client visit", "general_request": "Equipment request"}
    slow = {"leave_request": 1.2, "reimbursement": 3.0, "travel_claim": 4.0, "general_request": 2.4}
    for _ in range(64):
        code = rng.choices(list(titles), [6, 3, 2, 2])[0]
        flow = flows.get(code)
        if flow is None:
            continue
        who = rng.choice(people)
        day = ctx.today - timedelta(days=rng.randint(8, 540))
        done = at(day) + timedelta(hours=max(2, rng.expovariate(1 / (slow[code] * 24))))
        if done > utcnow():
            continue
        status = "approved" if rng.random() < 0.9 else "rejected"
        req = ApprovalRequest(workflow_id=flow.id, module=flow.module, entity_type="history", entity_id="0", title=f"{titles[code]}: {who.full_name}",
                              payload={"note": "Demo history"}, requested_by_id=who.id, status=status, current_step=1, created_at=at(day), completed_at=done)
        approver = ctx.hr if who.id != ctx.hr.id else ctx.admin
        req.steps.append(ApprovalStep(step_order=1, name="Reporting Manager", approver_type="user", approver_user_id=approver.id, status=status,
                                      comments=None if status == "approved" else "Please resubmit with the bill.", acted_by_id=approver.id, acted_at=done))
        db.add(req)
    db.flush()


def _grievances(ctx) -> None:
    from sqlalchemy import func

    from app.services import relations as rel

    db, rng = ctx.db, ctx.rng
    examples = db.scalars(select(GrievanceExample).where(GrievanceExample.category.in_(("facilities", "policy", "workload", "compensation"))).order_by(GrievanceExample.id)).all()
    if not examples:
        return
    n = db.scalar(select(func.count()).select_from(Grievance)) or 0
    staff = [e for e in ctx.people if e.status == EmployeeStatus.ACTIVE]
    for i in range(16):
        x = rng.choice(examples)
        e = rng.choice(staff)
        day = ctx.today - timedelta(days=rng.randint(25, 520))
        done = at(day) + timedelta(days={"high": 3, "medium": 8, "low": 13}[x.priority] * rng.uniform(0.4, 1.7))
        n += 1
        db.add(Grievance(reference=f"GRV-{n:04d}", employee_id=None if i % 2 else e.id, anonymous=bool(i % 2), reporter_key=rel.private_key("grievance", 10_000 + e.id),
                         subject=x.text[:60], description=x.text, category=x.category, priority=x.priority, classified_by="rules", status="closed",
                         assigned_to_id=ctx.hr.id, resolution="Resolved (demo history).", created_at=at(day), resolved_at=min(done, utcnow())))
    db.flush()


def _backdate_demo_hire(ctx) -> None:
    """The recruitment and onboarding demo creates its finished records in one go: give them realistic dates, so turnaround isn't 0 days."""
    db = ctx.db
    app = db.scalar(select(Application).join(Candidate).where(Candidate.email == "kavya.nair@example.com", Application.stage == Stage.JOINED))
    if app and (utcnow() - app.created_at).days < 5:
        joined = ctx.today - timedelta(days=3)
        app.created_at, app.stage_changed_at = at(joined - timedelta(days=44)), at(joined)
        for h, back in zip(app.history, (44, 39, 30, 18, 0)):
            h.changed_at = at(joined - timedelta(days=back))
        app.job.created_at = at(joined - timedelta(days=52))
    g = db.scalar(select(Grievance).where(Grievance.subject == "AC not working", Grievance.status == "resolved"))
    if g and g.resolved_at and (utcnow() - g.created_at).days < 5:
        g.created_at = g.resolved_at - timedelta(days=6)
    onb = db.scalar(select(Onboarding).where(Onboarding.email == "fatima.shaikh@example.com", Onboarding.status == "completed"))
    if onb and (utcnow() - onb.created_at).days < 5:
        onb.created_at, onb.completed_at = at(onb.joining_date - timedelta(days=8)), at(onb.joining_date + timedelta(days=6))
    db.flush()
