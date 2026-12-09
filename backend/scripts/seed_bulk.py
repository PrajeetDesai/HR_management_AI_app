"""
Sample data for a large organisation, to test performance:

    python -m scripts.seed --employees 5000        (or: python run.py --employees 5000)

Adds employees on top of the normal sample data until there are that many, with a year of payslips, three
months of attendance, leave, claims, appraisals, feedback, training, candidates, joiners and exits. Running it
again adds nothing. Rows are written in bulk, so this takes a minute or two and leaves no audit entries of its own.
"""
from __future__ import annotations

import random
import time as clock
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from app.core.permissions import Role
from app.models import (
    ApprovalRequest, ApprovalStep, ApprovalWorkflow, AuditLog, Department, Designation, Employee, Notification, PayrollRun, Project, Site, User,
)
from app.models.exits import ExitCase, ExitClearance, ExitEvent, ExitInterview, FnfSettlement
from app.models.onboarding import Onboarding, OnboardingTask
from app.models.payroll import (
    AttendanceDay, Claim, Holiday, LeaveBalance, LeaveRequest, LeaveType, OvertimeEntry, PayProfile, Payslip, Punch, Shift,
)
from app.models.recruitment import Application, ApplicationStageHistory, Candidate, Interview, Job, Offer, SkillDictionary
from app.models.relations import (
    Appraisal, AppraisalCycle, ERCase, EventParticipant, EngagementEvent, Feedback, Grievance, KpiDefinition, Survey, SurveyQuestion, SurveyResponse,
)
from app.models.workforce import BillableStatus, EmployeeMovement, EmployeeSkill, Training, TrainingNomination

CHUNK = 4000
UTC = timezone.utc


def _write(db: Session, model, rows: list[dict]) -> int:
    for i in range(0, len(rows), CHUNK):
        db.execute(insert(model.__table__), rows[i:i + CHUNK])
    return len(rows)


def _at(d: date, hour: int = 10) -> datetime:
    return datetime.combine(d, time(hour), tzinfo=UTC)


def seed_bulk(db: Session, total: int) -> None:
    from scripts.seed import FIRST, LAST, _aadhaar, _pan, _salary

    have = db.scalar(select(func.count(Employee.id))) or 0
    extra = total - have
    if extra <= 0:
        print(f"There are already {have} employees - nothing to add.")
        return
    started = clock.perf_counter()
    rng = random.Random(5000)
    today = date.today()
    hr = db.scalar(select(User).where(User.role == Role.HR).order_by(User.id))
    top = db.scalar(select(Employee).where(Employee.manager_id.is_(None), Employee.status == "active").order_by(Employee.id))
    if hr is None or top is None:
        print("Sample users are missing - run the normal seed first.")
        return
    depts = list(db.scalars(select(Department)))
    desigs = list(db.scalars(select(Designation)))
    sites, projects = list(db.scalars(select(Site))), list(db.scalars(select(Project)))
    password = db.scalar(select(User.hashed_password).where(User.id == hr.id))  # the sample password: one hash for everyone
    first_number = (db.scalar(select(func.max(Employee.id))) or 0) + 1
    salaries = [(ctc, _salary(ctc)) for ctc in range(220_000, 2_400_000, 20_000)]

    # ---- People: directors -> managers -> teams of about 12 ------------------------------------
    def person(n: int, level: str, manager_id: int | None) -> dict:
        i = first_number + n
        f, l = rng.choice(FIRST), rng.choice(LAST)
        joined = today - timedelta(days=rng.randint(40, 8 * 365))
        status = "active" if level != "staff" else rng.choices(["active", "notice", "exited"], [88, 3, 9])[0]
        left = None
        if status == "exited":
            left = joined + timedelta(days=rng.randint(30, max(31, (today - joined).days - 1)))
            left = min(left, today - timedelta(days=1))
        return {"employee_code": f"BLK{i:05d}", "first_name": f, "last_name": l, "email": f"{f}.{l}.{i}@example.com".lower(),
                "phone": f"+91 9{rng.randint(100000000, 999999999)}", "date_of_birth": date(rng.randint(1968, 2003), rng.randint(1, 12), rng.randint(1, 28)),
                "gender": rng.choice(["male", "female"]), "department_id": rng.choice(depts).id, "designation_id": rng.choice(desigs).id,
                "site_id": rng.choice(sites).id, "project_id": rng.choice(projects).id, "manager_id": manager_id, "joining_date": joined,
                "exit_date": left, "status": status, "aadhaar_number": _aadhaar(rng), "pan_number": _pan(rng),
                "bank_account_number": str(rng.randint(10**11, 10**12 - 1)), "bank_ifsc": f"HDFC0{rng.randint(100000, 999999)}", "bank_name": "HDFC Bank",
                "salary_structure": rng.choice(salaries)[1], "anonymized": False}

    directors, managers = max(1, extra // 400), max(1, extra // 13)
    rows = [person(n, "director", top.id) for n in range(directors)]
    _write(db, Employee, rows)
    ids = dict(db.execute(select(Employee.employee_code, Employee.id).where(Employee.employee_code.like("BLK%"))).all())
    director_ids = [ids[r["employee_code"]] for r in rows]
    rows = [person(directors + n, "manager", rng.choice(director_ids)) for n in range(managers)]
    _write(db, Employee, rows)
    ids = dict(db.execute(select(Employee.employee_code, Employee.id).where(Employee.employee_code.like("BLK%"))).all())
    manager_ids = [ids[r["employee_code"]] for r in rows]
    _write(db, Employee, [person(directors + managers + n, "staff", rng.choice(manager_ids)) for n in range(max(0, extra - directors - managers))])
    wanted = set(director_ids) | set(manager_ids)
    people = [SimpleNamespace(**r._mapping) for r in db.execute(select(
        Employee.id, Employee.employee_code, Employee.first_name, Employee.last_name, Employee.email, Employee.department_id, Employee.designation_id, Employee.site_id,
        Employee.project_id, Employee.manager_id, Employee.joining_date, Employee.exit_date, Employee.status).where(Employee.employee_code.like("BLK%")))]
    people.sort(key=lambda e: e.id)
    working = [e for e in people if e.status != "exited"]
    _write(db, User, [{"email": e.email, "full_name": f"{e.first_name} {e.last_name}", "hashed_password": password, "employee_id": e.id,
                       "role": Role.MANAGER if e.id in wanted else Role.EMPLOYEE} for e in working])
    user_of = dict(db.execute(select(User.employee_id, User.id).where(User.employee_id.is_not(None))).all())
    print(f"  {len(people)} employees, {len(working)} logins")

    _pay(db, rng, today, people, working, hr, salaries, sites)
    _time(db, rng, today, working, hr, user_of)
    _reviews(db, rng, today, working, hr, user_of)
    _workforce(db, rng, today, working, projects, sites, hr)
    _hiring(db, rng, today, working, depts, hr)
    _leaving(db, rng, today, people, hr)
    _records(db, rng, today, working, hr, user_of)
    db.flush()
    print(f"Added {extra} employees ({clock.perf_counter() - started:.0f} s).")


# ---- Payroll -------------------------------------------------------------------------------
def _pay(db, rng, today, people, working, hr, salaries, sites) -> None:
    from app.services.payroll.payroll import employee_month, rules_for

    numbers = iter(range(10**6, 10**8))
    profiles = []
    for e in working:
        n = next(numbers)
        profiles.append({"employee_id": e.id, "uan": f"10{n:010d}", "esic_number": f"31{n:08d}" if n % 5 == 0 else None, "biometric_id": f"B{n}"})
    _write(db, PayProfile, profiles)
    site_of = {s.id: s for s in sites}
    runs = db.scalars(select(PayrollRun).where(PayrollRun.status == "locked").order_by(PayrollRun.year.desc(), PayrollRun.month.desc()).limit(12)).all()
    level = {e.id: rng.randrange(len(salaries)) for e in people}
    count = 0
    for run in runs:
        start = date(run.year, run.month, 1)
        end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        rules, cache, rows, totals = rules_for(db, run.year, run.month), {}, [], defaultdict(float)
        for e in people:
            if e.joining_date > start or (e.exit_date and e.exit_date < end):
                continue
            key = (level[e.id], e.site_id, rng.choice((0, 0, 0, 0, 1, 2)))
            if key not in cache:
                someone = SimpleNamespace(salary_structure=salaries[key[0]][1], joining_date=date(2015, 1, 1), exit_date=None, site=site_of.get(e.site_id))
                profile = SimpleNamespace(uan="100000000000", esic_number=None, pt_state=None, pf_applicable=True)
                cache[key] = employee_month(db, someone, run.year, run.month, rules, profile, [], 0, [], key[2])
            r = cache[key]
            rows.append({"run_id": run.id, "employee_id": e.id, "days_in_month": r["days_in_month"], "paid_days": r["paid_days"], "lop_days": r["lop_days"],
                         "amounts": {k: r[k] for k in ("earnings", "deductions", "employer", "statutory", "gross", "net_pay")},
                         "notes": ["Imported history"]})
            totals["employees"] += 1
            totals["gross"] += r["gross"]
            totals["net_pay"] += r["net_pay"]
            totals["pf_employee"] += r["deductions"]["pf"]
            totals["pf_employer"] += r["employer"]["eps"] + r["employer"]["epf_diff"]
            totals["edli_admin"] += r["employer"]["edli"] + r["employer"]["pf_admin"]
            totals["esic_employee"] += r["deductions"]["esic"]
            totals["esic_employer"] += r["employer"]["esic"]
            totals["pt"] += r["deductions"]["pt"]
            totals["lop_days"] += r["lop_days"]
        count += _write(db, Payslip, rows)
        old = run.totals or {}
        run.totals = {k: round(old.get(k, 0) + v, 2) for k, v in {**dict.fromkeys(old, 0), **totals}.items()}
    _write(db, Claim, [{"employee_id": e.id, "kind": "reimbursement", "category": rng.choice(["medical", "internet", "fuel", "meals"]),
                        "bill_date": today - timedelta(days=rng.randint(1, 300)), "amount_claimed": a, "amount_eligible": a, "description": "Monthly bill",
                        "status": s, "amount_approved": a if s != "pending" else None, "requested_by_id": hr.id}
                       for e in rng.sample(working, min(len(working), 2500))
                       for a, s in [(float(rng.randint(2, 30) * 100), rng.choice(["pending", "approved", "paid", "paid", "rejected"]))]])
    db.flush()
    print(f"  {count} payslips in {len(runs)} payroll runs")


# ---- Attendance and leave --------------------------------------------------------------------
def _time(db, rng, today, working, hr, user_of) -> None:
    holidays = set(db.scalars(select(Holiday.day)))
    shift = db.scalar(select(Shift).where(Shift.is_default.is_(True)))
    days = [d for d in (today - timedelta(days=n) for n in range(92, 0, -1))]
    count, rows, overtime = 0, [], []
    blank = {"shift_id": shift.id, "first_in": None, "last_out": None, "worked_minutes": 0, "late_minutes": 0, "flags": []}
    for d in days:
        off = d.weekday() in (shift.weekly_offs or []) or d in holidays
        for e in working:
            if d < e.joining_date:
                continue
            row = {**blank, "employee_id": e.id, "day": d}
            r = rng.random()
            if off:
                row["status"] = "holiday" if d in holidays else "weekly_off"
            elif r < 0.02:
                row.update(status="absent", flags=["absent"])
            elif r < 0.05:
                row["status"] = "leave"
            else:
                late = rng.randint(15, 90) if r > 0.95 else 0
                begin = 9 * 60 + 30 + (late or rng.randint(-20, 8))
                worked = 9 * 60 + rng.randint(-10, 30)
                row.update(status="present", first_in=time(begin // 60, begin % 60), last_out=time(min(23, (begin + worked) // 60), (begin + worked) % 60),
                           worked_minutes=worked, late_minutes=late, flags=["late"] if late else [])
                if r > 0.985 and d > today - timedelta(days=40):
                    overtime.append({"employee_id": e.id, "day": d, "minutes": rng.choice([60, 90, 120]), "reason": "Month-end closing",
                                     "status": "pending" if d >= today.replace(day=1) else "approved"})
            rows.append(row)
        if len(rows) > 60_000:
            count += _write(db, AttendanceDay, rows)
            rows = []
    count += _write(db, AttendanceDay, rows)
    _write(db, OvertimeEntry, overtime)
    _write(db, Punch, [{"employee_id": e.id, "punched_at": datetime.combine(today - timedelta(days=back), time(h, rng.randint(0, 59))), "source": "device"}
                       for back in range(1, 4) for e in working for h in (9, 18)])
    kinds = [t for t in db.scalars(select(LeaveType)) if t.paid and t.annual_quota]
    _write(db, LeaveBalance, [{"employee_id": e.id, "leave_type_id": t.id, "year": today.year, "opening": float(rng.randint(0, 5)), "used": float(rng.randint(0, 5))}
                              for e in working for t in kinds])
    leaves = []
    for e in working:
        for _ in range(2):
            s = today + timedelta(days=rng.randint(-240, 25))
            n = rng.randint(1, 3)
            leaves.append({"employee_id": e.id, "leave_type_id": rng.choice(kinds).id, "start_date": s, "end_date": s + timedelta(days=n - 1), "days": float(n),
                           "reason": "Personal work", "status": "approved" if s < today or rng.random() < 0.8 else "pending", "requested_by_id": user_of[e.id]})
    _write(db, LeaveRequest, leaves)
    workflow = db.scalar(select(ApprovalWorkflow).where(ApprovalWorkflow.code == "leave_request"))
    pending = db.execute(select(LeaveRequest.id, LeaveRequest.employee_id, Employee.manager_id).join(Employee, LeaveRequest.employee_id == Employee.id)
                         .where(LeaveRequest.status == "pending", LeaveRequest.approval_request_id.is_(None), Employee.employee_code.like("BLK%"))).all()
    _write(db, ApprovalRequest, [{"workflow_id": workflow.id, "module": workflow.module, "entity_type": "leave", "entity_id": str(i),
                                  "title": "Leave request", "requested_by_id": user_of[e], "status": "pending"} for i, e, _ in pending])
    request_of = dict(db.execute(select(ApprovalRequest.entity_id, ApprovalRequest.id).where(ApprovalRequest.entity_type == "leave")).all())
    _write(db, ApprovalStep, [{"request_id": request_of[str(i)], "step_order": 1, "name": "Reporting manager", "approver_type": "reporting_manager",
                               "approver_user_id": user_of.get(m) or hr.id, "status": "pending"} for i, _, m in pending])
    for i, _, _ in pending:
        db.execute(LeaveRequest.__table__.update().where(LeaveRequest.id == i).values(approval_request_id=request_of[str(i)]))
    db.flush()
    print(f"  {count} attendance days, {len(leaves)} leave requests")


# ---- Appraisals, feedback, surveys, cases ------------------------------------------------------
def _reviews(db, rng, today, working, hr, user_of) -> None:
    kpis = defaultdict(list)
    for k in db.scalars(select(KpiDefinition)):
        kpis[k.designation_id].append({"id": k.id, "name": k.name, "target": k.target, "weight": k.weight})
    rows = []
    for cycle in db.scalars(select(AppraisalCycle).order_by(AppraisalCycle.id)).unique().all():
        for e in working:
            if e.joining_date > cycle.period_end:
                continue
            done = cycle.status == "closed" or rng.random() < 0.3
            score = round(rng.uniform(2.2, 4.9), 2)
            rows.append({"cycle_id": cycle.id, "employee_id": e.id, "reviewer_employee_id": e.manager_id, "kpis": kpis.get(e.designation_id, []),
                         "status": "completed" if done else rng.choice(["self_review", "manager_review"]), "score": score if done else None,
                         "rating": ("Outstanding" if score > 4.5 else "Exceeds" if score > 3.8 else "Meets" if score > 2.8 else "Below") if done else None})
    _write(db, Appraisal, rows)
    _write(db, Feedback, [{"employee_id": e.id, "giver_id": user_of.get(e.manager_id) or hr.id, "kind": rng.choice(["praise", "improvement", "general"]),
                           "text": "Good work on the last release.", "shared": True} for e in rng.sample(working, min(len(working), 3000))])
    for survey in db.scalars(select(Survey).order_by(Survey.id)).unique().all():
        questions = db.scalars(select(SurveyQuestion).where(SurveyQuestion.survey_id == survey.id)).all()
        answers = [{str(q.id): rng.randint(1, 5) if q.kind == "rating" else rng.choice(q.options or ["Yes"]) if q.kind == "choice" else "All fine, thank you."
                    for q in questions} for _ in range(40)]
        _write(db, SurveyResponse, [{"survey_id": survey.id, "respondent_key": f"{rng.getrandbits(256):064x}", "answers": rng.choice(answers), "department_id": e.department_id,
                                     "employee_id": None} for e in rng.sample(working, len(working) // 2)])
    number = (db.scalar(select(func.max(Grievance.id))) or 0) + 5000
    _write(db, Grievance, [{"reference": f"GRV-{number + n}", "employee_id": e.id, "reporter_key": f"{rng.getrandbits(256):064x}", "subject": "Shift change request",
                            "description": "Please review my shift.", "category": rng.choice(["compensation", "workload", "manager_conflict", "facilities", "policy", "other"]),
                            "priority": rng.choice(["high", "medium", "low"]), "classified_by": "rules", "status": rng.choice(["open", "in_progress", "resolved", "closed"])}
                           for n, e in enumerate(rng.sample(working, min(len(working), 200)))])
    _write(db, ERCase, [{"kind": rng.choice(["issue", "conflict", "retention"]), "title": "Follow-up needed", "description": "Logged by HR.",
                         "employee_ids": [rng.choice(working).id], "owner_id": hr.id, "status": rng.choice(["open", "in_progress", "resolved"])} for _ in range(120)])
    for event in db.scalars(select(EngagementEvent)).unique().all():
        _write(db, EventParticipant, [{"event_id": event.id, "employee_id": e.id, "rsvp": rng.choice(["yes", "no", "maybe"])}
                                      for e in rng.sample(working, min(len(working), 600))])
    db.flush()
    print(f"  {len(rows)} appraisals")


# ---- Workforce planning ------------------------------------------------------------------------
def _workforce(db, rng, today, working, projects, sites, hr) -> None:
    skills = list(db.scalars(select(SkillDictionary.id)))
    _write(db, EmployeeSkill, [{"employee_id": e.id, "skill_id": s, "level": rng.randint(1, 5)} for e in working for s in rng.sample(skills, 3)])
    _write(db, BillableStatus, [{"employee_id": e.id, "status": rng.choice(["billable", "billable", "bench", "non_billable"]), "project_id": rng.choice(projects).id,
                                 "start_date": max(e.joining_date, today - timedelta(days=rng.randint(30, 400)))} for e in working])
    _write(db, EmployeeMovement, [{"employee_id": e.id, "from_site_id": e.site_id, "to_site_id": rng.choice(sites).id, "reason": "Project need",
                                   "effective_date": today - timedelta(days=rng.randint(1, 700)), "created_by_id": hr.id}
                                  for e in rng.sample(working, min(len(working), 800))])
    _trainings(db, rng, today, working, skills, hr)
    db.flush()


def _trainings(db, rng, today, working, skills, hr) -> None:
    """Three trainings a week for a year, about as full as they would really be."""
    names = ["Safety induction", "Excel for managers", "Customer handling", "Python basics", "Fire drill", "Quality awareness"]
    rows = []
    for n in range(150):
        day = datetime.combine(today - timedelta(days=n * 2 - 20), time(10), tzinfo=timezone.utc)
        rows.append({"title": f"{rng.choice(names)} - batch {n + 1}", "description": "", "trainer": "Training team", "skill_id": rng.choice(skills),
                     "starts_at": day, "ends_at": day + timedelta(hours=3), "location": "Training room", "capacity": 30,
                     "status": "planned" if day.date() > today else "completed", "created_by_id": hr.id})
    first = db.scalar(select(func.max(Training.id))) or 0
    _write(db, Training, rows)
    nominations = []
    for t in db.scalars(select(Training).where(Training.id > first)).unique():
        done = t.status == "completed"
        for e in rng.sample(working, min(len(working), rng.randint(15, t.capacity))):
            status = rng.choice(["attended"] * 5 + ["absent"]) if done else "nominated"
            scored = status == "attended"
            pre = rng.randint(30, 70)
            nominations.append({"training_id": t.id, "employee_id": e.id, "status": status, "nominated_by_id": hr.id, "feedback_comment": "",
                                "pre_score": pre if scored else None, "post_score": min(100, pre + rng.randint(-5, 30)) if scored else None,
                                "feedback_rating": rng.randint(3, 5) if scored else None})
    _write(db, TrainingNomination, nominations)


# ---- Recruitment and onboarding ----------------------------------------------------------------
def _hiring(db, rng, today, working, depts, hr) -> None:
    from scripts.seed import FIRST, LAST

    skills = list(db.scalars(select(SkillDictionary.name)))
    _write(db, Job, [{"code": f"BLK-J{n:04d}", "title": rng.choice(["Python Developer", "Accountant", "Operations Executive", "Sales Executive", "Support Engineer"]),
                      "department_id": rng.choice(depts).id, "location": rng.choice(["Mumbai", "Pune", "Ahmedabad", "Bengaluru"]), "openings": rng.randint(1, 5),
                      "skills_required": rng.sample(skills, 4), "description": "A role in a growing team. " * 8, "status": rng.choice(["open", "open", "closed"]),
                      "salary_min": 400_000, "salary_max": 1_200_000, "hiring_manager_id": hr.id, "created_by_id": hr.id} for n in range(80)])
    jobs = list(db.scalars(select(Job.id).where(Job.code.like("BLK-J%"))))
    _write(db, Candidate, [{"full_name": f"{f} {l}", "email": f"{f}.{l}.c{n}@example.com".lower(), "phone": f"9{rng.randint(100000000, 999999999)}",
                            "location": rng.choice(["Mumbai", "Pune", "Ahmedabad", "Bengaluru"]), "current_title": "Executive", "total_experience": float(rng.randint(0, 15)),
                            "skills": rng.sample(skills, 5), "education": [], "expected_salary": rng.randint(3, 25) * 100_000, "source": rng.choice(["manual", "resume_upload", "job_portal", "referral"]),
                            "resume_text": "Experienced professional. " * 30, "created_by_id": hr.id}
                           for n in range(4000) for f, l in [(rng.choice(FIRST), rng.choice(LAST))]])
    candidates = list(db.scalars(select(Candidate.id).where(Candidate.email.like("%.c%@example.com"))))
    stages = ["applied", "applied", "applied", "screened", "screened", "interview", "offer", "joined", "rejected", "rejected"]
    pairs = {(rng.choice(jobs), c) for c in candidates for _ in range(rng.choice([1, 1, 2]))}
    _write(db, Application, [{"job_id": j, "candidate_id": c, "stage": rng.choice(stages), "score": float(rng.randint(30, 95)),
                              "stage_changed_at": _at(today - timedelta(days=rng.randint(1, 200)))} for j, c in sorted(pairs)])
    apps = db.execute(select(Application.id, Application.stage).where(Application.job_id.in_(jobs))).all()
    _write(db, ApplicationStageHistory, [{"application_id": a, "to_stage": s, "changed_by_id": hr.id} for a, s in apps])
    _write(db, Interview, [{"application_id": a, "starts_at": when, "ends_at": when + timedelta(hours=1), "ics_uid": f"blk-{a}@hrms", "organizer_id": hr.id,
                            "status": "completed" if when.date() < today else "scheduled"}
                           for a, s in apps if s in ("interview", "offer", "joined") for when in [_at(today + timedelta(days=rng.randint(-120, 20)), rng.randint(9, 17))]])
    _write(db, Offer, [{"application_id": a, "designation": "Executive", "joining_date": today + timedelta(days=rng.randint(-90, 60)), "annual_ctc": rng.randint(4, 15) * 100_000,
                        "expires_on": today + timedelta(days=20), "body": "Dear candidate, we are pleased to offer you the position.", "created_by_id": hr.id,
                        "status": "accepted" if s == "joined" else rng.choice(["sent", "draft", "approved"])} for a, s in apps if s in ("offer", "joined")])
    _write(db, Onboarding, [{"full_name": f"{rng.choice(FIRST)} {rng.choice(LAST)}", "email": f"joiner{n}@example.com", "designation": "Executive",
                             "department_id": rng.choice(depts).id, "joining_date": today + timedelta(days=rng.randint(-60, 40)), "annual_ctc": "600000",
                             "status": rng.choice(["in_progress", "completed"]), "created_by_id": hr.id, "manager_id": rng.choice(working).id} for n in range(400)])
    joiners = db.execute(select(Onboarding.id, Onboarding.status).where(Onboarding.email.like("joiner%@example.com"))).all()
    _write(db, OnboardingTask, [{"onboarding_id": j, "category": c, "title": t, "sort_order": n, "status": "done" if s == "completed" else rng.choice(["pending", "done"])}
                                for j, s in joiners for n, (c, t) in enumerate([("technical", "Code review exercise"), ("technical", "Domain test"), ("it", "Laptop"),
                                                                                ("it", "Email account"), ("it", "VPN access"), ("it", "ID card")])])
    db.flush()
    print(f"  {len(candidates)} candidates, {len(apps)} applications, {len(joiners)} joiners")


# ---- Exits -------------------------------------------------------------------------------------
def _leaving(db, rng, today, people, hr) -> None:
    gone = [e for e in people if e.status == "exited" and e.exit_date]
    serving = [e for e in people if e.status == "notice"]
    rows = []
    for e in gone + serving:
        last = e.exit_date or today + timedelta(days=rng.randint(1, 60))
        rows.append({"employee_id": e.id, "kind": "resignation", "reason": "Pursuing a new opportunity.", "resignation_date": last - timedelta(days=60), "notice_days": 60,
                     "policy_last_day": last, "last_working_day": last, "status": "completed" if e.exit_date else "notice", "created_by_id": hr.id,
                     "completed_at": _at(last) if e.exit_date else None})
    _write(db, ExitCase, rows)
    by_employee = {e.id: e for e in people}
    cases = [(i, by_employee[e]) for i, e in db.execute(select(ExitCase.id, ExitCase.employee_id)) if e in by_employee]
    _write(db, ExitClearance, [{"exit_id": i, "department": d, "items": [{"label": "Return equipment", "done": e.status == "exited"}],
                                "status": "cleared" if e.status == "exited" else "pending"} for i, e in cases for d in ("it", "finance", "admin", "manager")])
    _write(db, ExitEvent, [{"exit_id": i, "title": t, "at": _at(e.exit_date or today)} for i, e in cases for t in ("Resignation submitted", "Resignation accepted")])
    _write(db, ExitInterview, [{"exit_id": i, "primary_reason": rng.choice(["better_pay", "career_growth", "manager", "work_life"]), "conducted_on": e.exit_date,
                                "exit_kind": "resignation", "tenure_months": max(1, (e.exit_date - e.joining_date).days // 30), "department_id": e.department_id,
                                "site_id": e.site_id, "manager_id": e.manager_id, "ratings": {}, "reasons": [], "submitted_by_id": hr.id}
                               for i, e in cases if e.status == "exited" and rng.random() < 0.7])
    _write(db, FnfSettlement, [{"exit_id": i, "status": "approved", "amounts": {"earnings": [], "deductions": [], "manual": [], "calculation": {},
                                "total_earnings": 60000.0, "total_deductions": 4000.0, "net": 56000.0}} for i, e in cases if e.status == "exited"])
    db.flush()
    print(f"  {len(cases)} exits")


# ---- Notifications and the audit log -----------------------------------------------------------
def _records(db, rng, today, working, hr, user_of) -> None:
    _write(db, Notification, [{"user_id": user_of[e.id], "title": "Your leave was approved", "body": "", "category": "info", "is_read": rng.random() < 0.7}
                              for e in working for _ in range(4)])
    _write(db, AuditLog, [{"action": rng.choice(["create", "update", "login", "view_sensitive"]), "entity_type": rng.choice(["employees", "pay_leave_requests", "auth", "pay_claims"]),
                           "entity_id": str(rng.choice(working).id), "user_id": hr.id, "user_email": hr.email, "new_values": {"note": "sample"},
                           "timestamp": _at(today - timedelta(days=rng.randint(0, 365)), rng.randint(0, 23))} for _ in range(60_000)])
    db.flush()
