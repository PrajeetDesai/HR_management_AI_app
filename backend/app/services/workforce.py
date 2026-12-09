"""
Workforce planning calculations: headcount plan vs actual (4.1), site distribution (4.4),
movements applied to the employee master (4.5), billability (4.7), skill gap analysis (4.9)
and training effectiveness (4.10).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.employee import Department, Employee, EmployeeStatus, Site
from app.models.workforce import BillableStatus, EmployeeMovement, EmployeeSkill, HeadcountPlan, SkillRequirement, Training


def working(ids: set[int] | None = None) -> list:
    """Conditions for people who work here now (and, with ids, only those people)."""
    out = [Employee.status != EmployeeStatus.EXITED, Employee.anonymized.is_(False)]
    if ids is not None:
        out.append(Employee.id.in_(ids or {-1}))
    return out


def headcount(db: Session, year: int, ids: set[int] | None = None) -> list[dict]:
    """Planned vs actual per department, and per department+project where a plan names a project."""
    by_dept, by_dept_proj = defaultdict(int), defaultdict(int)
    for dept_id, project_id, count in db.execute(select(Employee.department_id, Employee.project_id, func.count())
                                                 .where(*working(ids), Employee.department_id.is_not(None))
                                                 .group_by(Employee.department_id, Employee.project_id)):
        by_dept[dept_id] += count
        by_dept_proj[(dept_id, project_id)] += count
    names = {i: name for i, name in db.execute(select(Department.id, Department.name))}
    plans = db.scalars(select(HeadcountPlan).where(HeadcountPlan.year == year)).unique().all()
    rows, planned_depts = [], set()
    for p in plans:
        actual = by_dept_proj[(p.department_id, p.project_id)] if p.project_id else by_dept[p.department_id]
        planned_depts.add(p.department_id) if not p.project_id else None
        rows.append({"id": p.id, "department": {"id": p.department_id, "name": p.department.name},
                     "project": {"id": p.project_id, "name": p.project.name} if p.project else None,
                     "planned": p.planned, "actual": actual, "gap": p.planned - actual, "note": p.note})
    for dept_id, count in by_dept.items():
        if dept_id not in planned_depts:
            rows.append({"id": None, "department": {"id": dept_id, "name": names[dept_id]}, "project": None,
                         "planned": None, "actual": count, "gap": None, "note": "No plan"})
    rows.sort(key=lambda r: (r["department"]["name"], r["project"]["name"] if r["project"] else ""))
    return rows


def sites(db: Session, ids: set[int] | None = None) -> list[dict]:
    people = select(Employee.site_id, func.count()).where(*working(ids)).group_by(Employee.site_id)
    kinds = (select(Employee.site_id, BillableStatus.status, func.count(Employee.id.distinct()))
             .join(BillableStatus, BillableStatus.employee_id == Employee.id)
             .where(*working(ids), BillableStatus.end_date.is_(None), BillableStatus.status.in_(("billable", "bench")))
             .group_by(Employee.site_id, BillableStatus.status))
    counts = {site: {"total": n, "billable": 0, "bench": 0} for site, n in db.execute(people)}
    for site, status, n in db.execute(kinds):
        counts[site][status] = n
    names = {s.id: s for s in db.scalars(select(Site))}
    return sorted(({"site": {"id": k, "name": names[k].name if k in names else "No site", "city": names[k].city if k in names else None}, **v}
                   for k, v in counts.items()), key=lambda r: -r["total"])


def apply_movement(db: Session, emp: Employee, data: dict, user_id: int | None) -> EmployeeMovement:
    to_site, to_project = data.get("to_site_id"), data.get("to_project_id")
    if to_site is None and to_project is None:
        raise AppError("Choose a new site or a new project.", code="no_change")
    if (to_site is None or to_site == emp.site_id) and (to_project is None or to_project == emp.project_id):
        raise AppError("The employee is already there.", code="no_change")
    mv = EmployeeMovement(employee_id=emp.id, from_site_id=emp.site_id, to_site_id=to_site if to_site is not None else emp.site_id,
                          from_project_id=emp.project_id, to_project_id=to_project if to_project is not None else emp.project_id,
                          effective_date=data["effective_date"], reason=data.get("reason") or "", created_by_id=user_id)
    db.add(mv)
    if data["effective_date"] <= date.today():  # future-dated moves are recorded and applied by HR on the day
        emp.site_id, emp.project_id = mv.to_site_id, mv.to_project_id
    db.flush()
    return mv


def set_billability(db: Session, emp_id: int, status: str, start: date, project_id: int | None, note: str) -> BillableStatus:
    if status == "billable" and not project_id:
        raise AppError("Billable status needs the client project.", code="project_required")
    cur = db.scalar(select(BillableStatus).where(BillableStatus.employee_id == emp_id, BillableStatus.end_date.is_(None)))
    if cur:
        if start <= cur.start_date:
            raise AppError(f"The new status must start after {cur.start_date.isoformat()}.", code="bad_date")
        cur.end_date = start - timedelta(days=1)
    row = BillableStatus(employee_id=emp_id, status=status, project_id=project_id, start_date=start, note=note)
    db.add(row)
    db.flush()
    return row


def bench_days(row: BillableStatus, today: date | None = None) -> int:
    return ((row.end_date or today or date.today()) - row.start_date).days + 1


# ---------------------------------------------------------------------------
# Gap analysis (4.9)
# ---------------------------------------------------------------------------
def gap_analysis(requirements: list[SkillRequirement], employees: list, skills: list) -> list[dict]:
    """
    For each requirement: people in scope (department and/or project) with level >= min_level vs needed.
    `employees` need id, full_name, department_id and project_id; `skills` need employee_id, skill_id and level.
    """
    people = {e.id: e for e in employees}
    having = defaultdict(list)  # skill -> [(level, person)]
    for s in skills:
        if s.level > 0 and s.employee_id in people:
            having[s.skill_id].append((s.level, people[s.employee_id]))
    out = []
    for r in requirements:
        scope = [(level, e) for level, e in having[r.skill_id] if (r.department_id is None or e.department_id == r.department_id)
                 and (r.project_id is None or e.project_id == r.project_id)]
        qualified = sum(1 for level, _ in scope if level >= r.min_level)
        near = [(level, e) for level, e in scope if level < r.min_level]
        gap = max(0, r.needed - qualified)
        out.append({"id": r.id, "skill": {"id": r.skill_id, "name": r.skill.name}, "min_level": r.min_level, "needed": r.needed,
                    "department": {"id": r.department_id, "name": r.department.name} if r.department else None,
                    "project": {"id": r.project_id, "name": r.project.name} if r.project else None,
                    "available": qualified, "gap": gap, "status": "met" if gap == 0 else "short",
                    "upskill_candidates": [{"id": e.id, "full_name": e.full_name, "level": level}
                                           for level, e in sorted(near, key=lambda x: -x[0])[:5]],
                    "note": r.note})
    out.sort(key=lambda x: (-x["gap"], x["skill"]["name"]))
    return out


def gaps(db: Session, ids: set[int] | None = None) -> list[dict]:
    reqs = db.scalars(select(SkillRequirement)).unique().all()
    full_name = func.trim(Employee.first_name + " " + Employee.last_name).label("full_name")
    people = db.execute(select(Employee.id, full_name, Employee.department_id, Employee.project_id).where(*working(ids))).all()
    skills = db.execute(select(EmployeeSkill.employee_id, EmployeeSkill.skill_id, EmployeeSkill.level)
                        .where(EmployeeSkill.skill_id.in_({r.skill_id for r in reqs} or {-1}))).all()
    return gap_analysis(reqs, people, skills)


# ---------------------------------------------------------------------------
# Training effectiveness (4.10)
# ---------------------------------------------------------------------------
def effectiveness(t: Training) -> dict:
    noms = [n for n in t.nominations if n.status != "withdrawn"]
    attended = [n for n in noms if n.status == "attended"]
    pairs = [(n.pre_score, n.post_score) for n in attended if n.pre_score is not None and n.post_score is not None]
    ratings = [n.feedback_rating for n in attended if n.feedback_rating]
    avg = lambda xs: round(sum(xs) / len(xs), 1) if xs else None  # noqa: E731
    pre, post = avg([p for p, _ in pairs]), avg([q for _, q in pairs])
    return {"nominated": len(noms), "attended": len(attended), "attendance_rate": round(len(attended) / len(noms) * 100) if noms else None,
            "avg_pre": pre, "avg_post": post, "avg_gain": round(post - pre, 1) if pairs else None,
            "improved": sum(1 for p, q in pairs if q > p), "assessed": len(pairs), "avg_feedback": avg(ratings)}
