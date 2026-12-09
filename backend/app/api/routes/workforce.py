"""Workforce Planning API (module workforce_planning): headcount, sites, skills, gaps, movements, billability, training."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import DB, require_permission
from app.api.routes.payroll.common import emp_mini, name_search
from app.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module
from app.models.employee import Department, Employee, Project, Site
from app.models.recruitment import SkillDictionary
from app.models.user import User
from app.models.workforce import (
    BillableStatus, EmployeeMovement, EmployeeSkill, HeadcountPlan, SkillRequirement, Training, TrainingNomination,
)
from app.schemas.common import LongText, Message, SafeStr
from app.services import workforce as svc
from app.services.access_scope import visible_employee_ids
from app.services.paging import PageNo, PageSize, paged
from app.services.recruitment.scheduling import as_utc

M = Module.WORKFORCE_PLANNING
CanView = Depends(require_permission(M, Action.VIEW))
CanCreate = Depends(require_permission(M, Action.CREATE))
CanUpdate = Depends(require_permission(M, Action.UPDATE))
router = APIRouter(prefix="/workforce", tags=["Workforce planning"])


def scope(db, user: User) -> set[int] | None:
    return visible_employee_ids(db, user)


def in_scope(db, user: User, employee_id: int) -> Employee:
    ids = scope(db, user)
    emp = db.get(Employee, employee_id)
    if emp is None or (ids is not None and employee_id not in ids):
        raise NotFoundError("Employee not found")
    return emp


def lookup(obj) -> dict | None:
    return {"id": obj.id, "name": obj.name} if obj else None


# ---- Headcount (4.1) & sites (4.4) ------------------------------------------------------
@router.get("/headcount", summary="Planned vs actual headcount by department and project")
def headcount(db: DB, user: User = CanView, year: int | None = Query(None, ge=2000, le=2100)):
    return svc.headcount(db, year or date.today().year, scope(db, user))


class PlanIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    department_id: int
    project_id: int | None = None
    planned: int = Field(ge=0, le=100000)
    note: LongText = ""


@router.put("/headcount", summary="Create or update a headcount plan line")
def save_plan(body: PlanIn, db: DB, _: User = CanUpdate):
    if not db.get(Department, body.department_id) or (body.project_id and not db.get(Project, body.project_id)):
        raise NotFoundError("Department or project not found")
    p = db.scalar(select(HeadcountPlan).where(HeadcountPlan.year == body.year, HeadcountPlan.department_id == body.department_id,
                                              HeadcountPlan.project_id.is_(None) if body.project_id is None else HeadcountPlan.project_id == body.project_id))
    if p is None:
        p = HeadcountPlan(year=body.year, department_id=body.department_id, project_id=body.project_id)
        db.add(p)
    p.planned, p.note = body.planned, body.note
    db.commit()
    return Message(detail="Plan saved")


@router.delete("/headcount/{plan_id}", response_model=Message)
def delete_plan(plan_id: int, db: DB, _: User = CanUpdate):
    p = db.get(HeadcountPlan, plan_id)
    if p is None:
        raise NotFoundError("Plan not found")
    db.delete(p)
    db.commit()
    return Message(detail="Plan removed")


@router.get("/sites", summary="Employees per site (with billable and bench counts)")
def sites(db: DB, user: User = CanView):
    return svc.sites(db, scope(db, user))


# ---- Skills (4.2) & gaps (4.9) -------------------------------------------------------------
@router.get("/skills/catalog")
def catalog(db: DB, _: User = CanView):
    return [{"id": s.id, "name": s.name, "category": s.category} for s in db.scalars(select(SkillDictionary).order_by(SkillDictionary.category, SkillDictionary.name))]


@router.get("/skills/matrix", summary="Skills matrix (heatmap): employees x skills x level, one page of employees")
def matrix(db: DB, user: User = CanView, department_id: int | None = None, category: SafeStr | None = Query(None, max_length=60),
           search: SafeStr | None = Query(None, max_length=80), page: PageNo = 1, page_size: PageSize = 50):
    who = svc.working(scope(db, user))
    if department_id is not None:
        who.append(Employee.department_id == department_id)
    used = select(EmployeeSkill.skill_id).join(Employee, Employee.id == EmployeeSkill.employee_id).where(*who)
    skills_stmt = select(SkillDictionary).where(SkillDictionary.id.in_(used)).order_by(SkillDictionary.category, SkillDictionary.name)
    if category:
        skills_stmt = skills_stmt.where(SkillDictionary.category == category)
    skills = db.scalars(skills_stmt).all()
    shown = {s.id for s in skills}
    people = select(Employee).where(*who, select(EmployeeSkill.id).where(EmployeeSkill.employee_id == Employee.id,
                                                                         EmployeeSkill.skill_id.in_(shown or {-1})).exists())
    if search:
        people = people.where(name_search(search))
    emps, meta = paged(db, people.order_by(Employee.first_name, Employee.last_name, Employee.id), page, page_size)
    levels = {(e, s): level for e, s, level in db.execute(
        select(EmployeeSkill.employee_id, EmployeeSkill.skill_id, EmployeeSkill.level)
        .where(EmployeeSkill.employee_id.in_({e.id for e in emps} or {-1}), EmployeeSkill.skill_id.in_(shown or {-1})))}
    return {"skills": [{"id": s.id, "name": s.name, "category": s.category} for s in skills],
            "employees": [{**emp_mini(e), "levels": {str(s.id): levels.get((e.id, s.id), 0) for s in skills}} for e in emps],
            "categories": sorted(db.scalars(select(SkillDictionary.category).distinct()).all()), **meta}


class SkillLevelIn(BaseModel):
    skill_id: int
    level: int = Field(ge=0, le=5)  # 0 removes the skill


@router.put("/skills/{employee_id}", summary="Set an employee's level for a skill (managers: their team)")
def set_skill(employee_id: int, body: SkillLevelIn, db: DB, user: User = CanCreate):
    in_scope(db, user, employee_id)
    if user.employee_id == employee_id and user.role not in ("admin", "hr"):
        raise PermissionDeniedError("Your manager or HR assesses your skills.")
    if not db.get(SkillDictionary, body.skill_id):
        raise NotFoundError("Skill not found")
    row = db.scalar(select(EmployeeSkill).where(EmployeeSkill.employee_id == employee_id, EmployeeSkill.skill_id == body.skill_id))
    if body.level == 0:
        if row:
            db.delete(row)
    elif row:
        row.level, row.assessed_by_id = body.level, user.id
    else:
        db.add(EmployeeSkill(employee_id=employee_id, skill_id=body.skill_id, level=body.level, assessed_by_id=user.id))
    db.commit()
    return Message(detail="Skill saved")


@router.get("/requirements")
def requirements(db: DB, _: User = CanView):
    return [{"id": r.id, "skill": lookup(r.skill), "min_level": r.min_level, "needed": r.needed, "department": lookup(r.department),
             "project": lookup(r.project), "note": r.note} for r in db.scalars(select(SkillRequirement)).unique()]


class RequirementIn(BaseModel):
    skill_id: int
    department_id: int | None = None
    project_id: int | None = None
    min_level: int = Field(3, ge=1, le=5)
    needed: int = Field(1, ge=1, le=10000)
    note: LongText = ""


@router.post("/requirements", status_code=201)
def add_requirement(body: RequirementIn, db: DB, _: User = CanUpdate):
    if not db.get(SkillDictionary, body.skill_id):
        raise NotFoundError("Skill not found")
    if (body.department_id and not db.get(Department, body.department_id)) or (body.project_id and not db.get(Project, body.project_id)):
        raise NotFoundError("Department or project not found")
    db.add(SkillRequirement(**body.model_dump()))
    db.commit()
    return Message(detail="Requirement added")


@router.delete("/requirements/{req_id}", response_model=Message)
def delete_requirement(req_id: int, db: DB, _: User = CanUpdate):
    r = db.get(SkillRequirement, req_id)
    if r is None:
        raise NotFoundError("Requirement not found")
    db.delete(r)
    db.commit()
    return Message(detail="Requirement removed")


@router.get("/gaps", summary="Required vs available skills")
def gaps(db: DB, user: User = CanView):
    return svc.gaps(db, scope(db, user))


# ---- Movements (4.5) & billability (4.7) -------------------------------------------------------
def movement_out(m: EmployeeMovement) -> dict:
    return {"id": m.id, "employee": emp_mini(m.employee), "effective_date": m.effective_date, "reason": m.reason,
            "from_site": lookup(m.from_site), "to_site": lookup(m.to_site), "from_project": lookup(m.from_project), "to_project": lookup(m.to_project),
            "created_at": m.created_at}


@router.get("/movements", summary="Movement history, newest first")
def movements(db: DB, user: User = CanView, employee_id: int | None = None, search: SafeStr | None = Query(None, max_length=80),
              page: PageNo = 1, page_size: PageSize = 20):
    ids = scope(db, user)
    stmt = select(EmployeeMovement)
    if ids is not None:
        stmt = stmt.where(EmployeeMovement.employee_id.in_(ids or {-1}))
    if employee_id:
        stmt = stmt.where(EmployeeMovement.employee_id == employee_id)
    if search:
        stmt = stmt.where(EmployeeMovement.employee_id.in_(select(Employee.id).where(name_search(search))))
    rows, meta = paged(db, stmt.order_by(EmployeeMovement.effective_date.desc(), EmployeeMovement.id.desc()), page, page_size)
    return {"items": [movement_out(m) for m in rows], **meta}


class MovementIn(BaseModel):
    employee_id: int
    to_site_id: int | None = None
    to_project_id: int | None = None
    effective_date: date
    reason: LongText = ""


@router.post("/movements", status_code=201, summary="Transfer an employee (updates the employee record; kept in history)")
def move(body: MovementIn, db: DB, user: User = CanUpdate):
    emp = db.get(Employee, body.employee_id)
    if emp is None:
        raise NotFoundError("Employee not found")
    if (body.to_site_id and not db.get(Site, body.to_site_id)) or (body.to_project_id and not db.get(Project, body.to_project_id)):
        raise NotFoundError("Site or project not found")
    m = svc.apply_movement(db, emp, body.model_dump(), user.id)
    db.commit()
    return movement_out(m)


def bill_out(b: BillableStatus) -> dict:
    return {"id": b.id, "employee": emp_mini(b.employee), "status": b.status, "project": lookup(b.project), "start_date": b.start_date,
            "end_date": b.end_date, "days": svc.bench_days(b), "note": b.note}


@router.get("/billability", summary="Current billable / bench status (or full history)")
def billability(db: DB, user: User = CanView, status: str | None = Query(None, pattern="^(billable|bench|non_billable)$"), history: bool = False,
                search: SafeStr | None = Query(None, max_length=80), page: PageNo = 1, page_size: PageSize = 20):
    who = [BillableStatus.employee_id.in_(select(Employee.id).where(*svc.working(scope(db, user))))]
    current = BillableStatus.end_date.is_(None)
    stmt = select(BillableStatus).where(*who)
    if not history:
        stmt = stmt.where(current)
    if status:
        stmt = stmt.where(BillableStatus.status == status)
    if search:
        stmt = stmt.where(BillableStatus.employee_id.in_(select(Employee.id).where(name_search(search))))
    rows, meta = paged(db, stmt.order_by(BillableStatus.start_date.desc(), BillableStatus.id.desc()), page, page_size)
    counts = {s: n for s, n in db.execute(select(BillableStatus.status, func.count()).where(*who, current).group_by(BillableStatus.status))}
    today = date.today()
    bench = [(today - d).days + 1 for d in db.scalars(select(BillableStatus.start_date).where(*who, current, BillableStatus.status == "bench"))]
    return {"items": [bill_out(b) for b in rows], **meta, "summary": {s: counts.get(s, 0) for s in ("billable", "bench", "non_billable")},
            "avg_bench_days": round(sum(bench) / max(1, len(bench)))}


class BillIn(BaseModel):
    employee_id: int
    status: str = Field(pattern="^(billable|bench|non_billable)$")
    project_id: int | None = None
    start_date: date
    note: LongText = ""


@router.post("/billability", status_code=201, summary="Start a new status (closes the current one)")
def set_billability(body: BillIn, db: DB, _: User = CanUpdate):
    if db.get(Employee, body.employee_id) is None:
        raise NotFoundError("Employee not found")
    if body.project_id and not db.get(Project, body.project_id):
        raise NotFoundError("Project not found")
    b = svc.set_billability(db, body.employee_id, body.status, body.start_date, body.project_id, body.note)
    db.commit()
    return bill_out(b)


# ---- Training (4.8, 4.10) ------------------------------------------------------------------------
def training_out(t: Training, ids: set[int] | None) -> dict:
    noms = [n for n in t.nominations if ids is None or n.employee_id in ids]
    return {"id": t.id, "title": t.title, "description": t.description, "trainer": t.trainer, "skill": lookup(t.skill),
            "starts_at": t.starts_at, "ends_at": t.ends_at, "location": t.location, "capacity": t.capacity, "status": t.status,
            "seats_taken": sum(1 for n in t.nominations if n.status != "withdrawn"), "effectiveness": svc.effectiveness(t),
            "nominations": [{"id": n.id, "employee": emp_mini(n.employee), "status": n.status, "pre_score": n.pre_score, "post_score": n.post_score,
                             "feedback_rating": n.feedback_rating, "feedback_comment": n.feedback_comment} for n in noms]}


@router.get("/trainings", summary="Training calendar, newest first")
def trainings(db: DB, user: User = CanView, upcoming: bool = False, page: PageNo = 1, page_size: PageSize = 10):
    ids = scope(db, user)
    stmt = select(Training)
    if upcoming:
        stmt = stmt.where(Training.ends_at >= datetime.now().astimezone())
    rows, meta = paged(db, stmt.order_by(Training.starts_at.desc(), Training.id.desc()), page, page_size)
    return {"items": [training_out(t, ids) for t in rows], **meta}


class TrainingIn(BaseModel):
    title: SafeStr = Field(max_length=150)
    description: LongText = ""
    trainer: SafeStr | None = None
    skill_id: int | None = None
    starts_at: datetime
    duration_hours: float = Field(2, gt=0, le=200)
    location: SafeStr | None = None
    capacity: int = Field(20, ge=1, le=1000)


@router.post("/trainings", status_code=201)
def create_training(body: TrainingIn, db: DB, user: User = CanUpdate):
    if body.starts_at.tzinfo is None:
        raise AppError("Include a time-zone offset in starts_at.", code="tz_required")
    if not 2000 <= body.starts_at.year <= 2100:
        raise AppError("Choose a date between 2000 and 2100.", code="bad_dates")
    if body.skill_id and not db.get(SkillDictionary, body.skill_id):
        raise NotFoundError("Skill not found")
    start = as_utc(body.starts_at)
    t = Training(**body.model_dump(exclude={"duration_hours", "starts_at"}), starts_at=start, ends_at=start + timedelta(hours=body.duration_hours),
                 created_by_id=user.id)
    db.add(t)
    db.commit()
    return training_out(t, None)


class TrainingStatusIn(BaseModel):
    status: str = Field(pattern="^(planned|completed|cancelled)$")


@router.post("/trainings/{training_id}/status")
def training_status(training_id: int, body: TrainingStatusIn, db: DB, _: User = CanUpdate):
    t = db.get(Training, training_id)
    if t is None:
        raise NotFoundError("Training not found")
    t.status = body.status
    db.commit()
    return training_out(t, None)


class NominateIn(BaseModel):
    employee_ids: list[int] = Field(min_length=1, max_length=500)


@router.post("/trainings/{training_id}/nominate", summary="Nominate employees (managers: their team)")
def nominate(training_id: int, body: NominateIn, db: DB, user: User = CanCreate):
    t = db.get(Training, training_id)
    if t is None:
        raise NotFoundError("Training not found")
    if t.status != "planned":
        raise AppError("Nominations are closed for this training.", code="closed")
    taken = {n.employee_id for n in t.nominations if n.status != "withdrawn"}
    new = [i for i in dict.fromkeys(body.employee_ids) if i not in taken]
    if len(taken) + len(new) > t.capacity:
        raise ConflictError(f"Only {t.capacity - len(taken)} seat(s) left.")
    for emp_id in new:
        in_scope(db, user, emp_id)
        existing = next((n for n in t.nominations if n.employee_id == emp_id), None)
        if existing:
            existing.status = "nominated"
        else:
            t.nominations.append(TrainingNomination(employee_id=emp_id, nominated_by_id=user.id))
    db.commit()
    return training_out(t, scope(db, user))


class NominationIn(BaseModel):
    status: str | None = Field(None, pattern="^(nominated|attended|absent|withdrawn)$")
    pre_score: float | None = Field(None, ge=0, le=100)
    post_score: float | None = Field(None, ge=0, le=100)
    feedback_rating: int | None = Field(None, ge=1, le=5)
    feedback_comment: LongText | None = None


@router.patch("/nominations/{nomination_id}", summary="Attendance, pre/post scores and feedback")
def update_nomination(nomination_id: int, body: NominationIn, db: DB, _: User = CanUpdate):
    n = db.get(TrainingNomination, nomination_id)
    if n is None:
        raise NotFoundError("Nomination not found")
    data = body.model_dump(exclude_unset=True)
    if (data.get("post_score") is not None or data.get("feedback_rating")) and (data.get("status") or n.status) != "attended":
        raise AppError("Record post-training scores and feedback only for people who attended.", code="not_attended")
    for k, v in data.items():
        if v is not None or k != "status":
            setattr(n, k, v)
    db.commit()
    return training_out(n.training, None)

