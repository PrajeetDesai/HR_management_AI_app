"""Employee Relations API (module employee_relations)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select

from app.api.deps import DB, require_permission
from app.api.routes.payroll.common import emp_mini
from app.api.routes.strategic import is_staff
from app.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module
from app.db.base import utcnow
from app.models.employee import Department, Designation, Employee, EmployeeStatus
from app.models.relations import (
    Appraisal, AppraisalCycle, CaseNote, EngagementEvent, ERCase, EventParticipant, Feedback, Grievance, GrievanceExample, GrievanceNote,
    IncrementProposal, KpiDefinition, Survey, SurveyQuestion, SurveyResponse,
)
from app.models.user import User
from app.schemas.common import LongText, Message, SafeStr
from app.services import approval_engine as approvals
from app.services import audit, notifications
from app.services import relations as svc
from app.services.access_scope import visible_employee_ids
from app.services.paging import paged
from app.services.permissions import has_permission
from app.services.search import words

M = Module.EMPLOYEE_RELATIONS
CanView = Depends(require_permission(M, Action.VIEW))
CanCreate = Depends(require_permission(M, Action.CREATE))
CanUpdate = Depends(require_permission(M, Action.UPDATE))
router = APIRouter(prefix="/relations", tags=["Employee relations"])
MIN_GROUP = 3  # anonymous results are only broken down for groups of at least 3 people


def is_hr(db, user: User) -> bool:
    return has_permission(db, user.role, M, Action.UPDATE)


def me(user: User) -> int:
    if user.employee_id is None:
        raise AppError("Your login isn't linked to an employee record.", code="no_employee")
    return user.employee_id


def team_ids(db, user: User) -> set[int] | None:
    return visible_employee_ids(db, user)


def require_staff(db, user: User) -> None:
    if not is_staff(db, user):
        raise PermissionDeniedError("This is for HR and managers.")


def check_assignee(db, user_id: int | None, *, hr_only: bool = False) -> None:
    """Confidential records can be given only to people who work on them."""
    if user_id is None:
        return
    target = db.get(User, user_id)
    if target is None or not target.is_active or not (is_hr(db, target) or (not hr_only and is_staff(db, target))):
        raise AppError("Choose an active HR user." if hr_only else "Choose an active HR user or manager.", code="bad_assignee")


def name_search(stmt, q: str | None):
    """Every word typed must be in the name or the employee code."""
    return stmt.where(words(q, Employee.first_name, Employee.last_name, Employee.employee_code)) if q else stmt


# =========================================================================================
# Surveys (6.1)
# =========================================================================================
class QuestionIn(BaseModel):
    text: SafeStr = Field(max_length=300)
    kind: str = Field(pattern="^(rating|choice|text)$")
    options: list[SafeStr] = Field(default_factory=list, max_length=12)
    required: bool = True


class SurveyIn(BaseModel):
    title: SafeStr = Field(max_length=150)
    description: LongText = ""
    anonymous: bool = True
    closes_on: date | None = None
    questions: list[QuestionIn] = Field(min_length=1, max_length=40)


def survey_out(db, s: Survey, user: User) -> dict:
    count = db.scalar(select(func.count()).select_from(SurveyResponse).where(SurveyResponse.survey_id == s.id)) or 0
    responded = db.scalar(select(SurveyResponse.id).where(SurveyResponse.survey_id == s.id,
                                                          SurveyResponse.respondent_key == svc.private_key("survey", user.id, s.id))) is not None
    return {"id": s.id, "title": s.title, "description": s.description, "anonymous": s.anonymous, "status": s.status, "closes_on": s.closes_on,
            "responses": count, "responded": responded, "created_at": s.created_at,
            "questions": [{"id": q.id, "text": q.text, "kind": q.kind, "options": q.options, "required": q.required} for q in s.questions]}


@router.get("/surveys")
def surveys(db: DB, user: User = CanView):
    stmt = select(Survey).order_by(Survey.created_at.desc())
    if not is_hr(db, user):
        stmt = stmt.where(Survey.status.in_(["open", "closed"]))
    return [survey_out(db, s, user) for s in db.scalars(stmt).unique()]


def _set_questions(s: Survey, questions: list[QuestionIn]) -> None:
    for q in questions:
        if q.kind == "choice" and len(q.options) < 2:
            raise AppError(f"'{q.text}': add at least two options.", code="bad_question")
    s.questions.clear()
    for i, q in enumerate(questions):
        s.questions.append(SurveyQuestion(position=i, text=q.text, kind=q.kind, options=q.options if q.kind == "choice" else [], required=q.required))


@router.post("/surveys", status_code=201)
def create_survey(body: SurveyIn, db: DB, user: User = CanUpdate):
    s = Survey(title=body.title, description=body.description, anonymous=body.anonymous, closes_on=body.closes_on, created_by_id=user.id)
    _set_questions(s, body.questions)
    db.add(s)
    db.commit()
    return survey_out(db, s, user)


@router.put("/surveys/{survey_id}")
def update_survey(survey_id: int, body: SurveyIn, db: DB, user: User = CanUpdate):
    s = db.get(Survey, survey_id)
    if s is None:
        raise NotFoundError("Survey not found")
    if s.status != "draft":
        raise AppError("Only draft surveys can be edited.", code="locked")
    s.title, s.description, s.anonymous, s.closes_on = body.title, body.description, body.anonymous, body.closes_on
    _set_questions(s, body.questions)
    db.commit()
    return survey_out(db, s, user)


class StatusIn(BaseModel):
    status: str = Field(pattern="^(open|closed)$")


@router.post("/surveys/{survey_id}/status", summary="Open (publish) or close a survey")
def survey_status(survey_id: int, body: StatusIn, db: DB, user: User = CanUpdate):
    s = db.get(Survey, survey_id)
    if s is None:
        raise NotFoundError("Survey not found")
    if body.status == "open" and s.status == "draft":
        users = db.scalars(select(User).where(User.is_active.is_(True), User.employee_id.is_not(None))).all()
        notifications.notify(db, {u.id for u in users} - {user.id}, f"Survey: {s.title}",
                             "Your views help us improve. " + ("Responses are anonymous." if s.anonymous else ""),
                             link="/employee-relations?tab=surveys", category="info", email=False)
    s.status = body.status
    db.commit()
    return survey_out(db, s, user)


class ResponseIn(BaseModel):
    answers: dict[str, LongText | int | float] = Field(max_length=100)


@router.post("/surveys/{survey_id}/responses", status_code=201)
def respond(survey_id: int, body: ResponseIn, request: Request, db: DB, user: User = CanCreate):
    s = db.get(Survey, survey_id)
    if s is None or s.status != "open":
        raise AppError("This survey is not open.", code="closed")
    if s.anonymous:
        audit.anonymise_request(request)
    if s.closes_on and s.closes_on < date.today():
        raise AppError("This survey has closed.", code="closed")
    key = svc.private_key("survey", user.id, s.id)
    if db.scalar(select(SurveyResponse.id).where(SurveyResponse.survey_id == s.id, SurveyResponse.respondent_key == key)):
        raise ConflictError("You have already answered this survey.")
    answers, senti = {}, {}
    for q in s.questions:
        v = body.answers.get(str(q.id))
        if v in (None, ""):
            if q.required:
                raise AppError(f"Answer: {q.text}", code="required")
            continue
        if q.kind == "rating":
            if not isinstance(v, (int, float)) or not 1 <= v <= 5:
                raise AppError(f"'{q.text}' needs a rating from 1 to 5.", code="bad_answer")
            v = int(v)
        elif q.kind == "choice" and v not in q.options:
            raise AppError(f"'{q.text}': choose one of the options.", code="bad_answer")
        elif q.kind == "text":
            v = str(v).strip()[:2000]
            senti[str(q.id)] = svc.sentiment(v)
        answers[str(q.id)] = v
    emp = db.get(Employee, user.employee_id) if user.employee_id else None
    db.add(SurveyResponse(survey_id=s.id, employee_id=None if s.anonymous else (emp.id if emp else None), respondent_key=key,
                          department_id=emp.department_id if emp else None, answers=answers, sentiment=senti))
    db.commit()
    return Message(detail="Thank you - your response was recorded" + (" anonymously." if s.anonymous else "."))


@router.get("/surveys/{survey_id}/results", summary="Aggregated results, sentiment and topics (HR)")
def results(survey_id: int, db: DB, user: User = CanUpdate):
    s = db.get(Survey, survey_id)
    if s is None:
        raise NotFoundError("Survey not found")
    rows = db.scalars(select(SurveyResponse).where(SurveyResponse.survey_id == s.id)).all()
    out = []
    for q in s.questions:
        vals = [r.answers.get(str(q.id)) for r in rows if r.answers.get(str(q.id)) not in (None, "")]
        item = {"id": q.id, "text": q.text, "kind": q.kind, "answered": len(vals)}
        if q.kind == "rating":
            item["average"] = round(sum(vals) / len(vals), 2) if vals else None
            item["distribution"] = [sum(1 for v in vals if v == n) for n in range(1, 6)]
        elif q.kind == "choice":
            item["counts"] = {o: sum(1 for v in vals if v == o) for o in q.options}
        else:
            scores = [r.sentiment.get(str(q.id)) for r in rows if r.sentiment.get(str(q.id)) is not None]
            labels = [svc.sentiment_label(x) for x in scores]
            item["sentiment"] = {"average": round(sum(scores) / len(scores), 3) if scores else None,
                                 **{lab: labels.count(lab) for lab in ("positive", "neutral", "negative")}}
            item["topics"] = svc.topics(vals)
            item["comments"] = [{"text": v, "sentiment": svc.sentiment_label(r.sentiment.get(str(q.id), 0))}
                                for r, v in ((r, r.answers.get(str(q.id))) for r in rows) if v][:200]
        out.append(item)
    by_dept = defaultdict(list)
    ratings = [q for q in s.questions if q.kind == "rating"]
    for r in rows:
        vals = [r.answers.get(str(q.id)) for q in ratings if isinstance(r.answers.get(str(q.id)), int)]
        if vals:
            by_dept[r.department_id].append(sum(vals) / len(vals))
    depts = [{"department": (db.get(Department, d).name if d and db.get(Department, d) else "Unknown"), "responses": len(v),
              "average": round(sum(v) / len(v), 2) if len(v) >= MIN_GROUP else None} for d, v in by_dept.items()]
    return {"survey": survey_out(db, s, user), "responses": len(rows), "questions": out,
            "departments": sorted(depts, key=lambda d: d["department"]), "min_group": MIN_GROUP}


# =========================================================================================
# Grievances (6.3)
# =========================================================================================
def note_author(g: Grievance, n: GrievanceNote, *, hr: bool) -> str:
    """Notes by an anonymous reporter are stored without an author."""
    if n.author_id is None or n.author is None:
        return ("Anonymous reporter" if hr else "You") if g.anonymous else "Former user"
    if hr or not g.anonymous or n.author.role in ("hr", "admin"):
        return n.author.full_name
    return "You"


def grievance_out(g: Grievance, *, hr: bool) -> dict:
    out = {"id": g.id, "reference": g.reference, "subject": g.subject, "description": g.description, "anonymous": g.anonymous,
           "category": g.category, "priority": g.priority, "status": g.status, "resolution": g.resolution, "resolved_at": g.resolved_at,
           "created_at": g.created_at, "updated_at": g.updated_at,
           "notes": [{"id": n.id, "body": n.body, "internal": n.internal, "created_at": n.created_at,
                      "author": note_author(g, n, hr=hr)} for n in g.notes if hr or not n.internal]}
    if hr:
        out.update({"employee": None if g.anonymous else emp_mini(g.employee), "classified_by": g.classified_by, "confidence": g.confidence,
                    "suggestion": g.suggestion, "assigned_to": {"id": g.assigned_to.id, "full_name": g.assigned_to.full_name} if g.assigned_to else None})
    return out


class GrievanceIn(BaseModel):
    subject: SafeStr = Field(max_length=200)
    description: LongText = Field(min_length=10)
    anonymous: bool = False


class TextIn(BaseModel):
    text: LongText = Field(min_length=3)


@router.post("/grievances/classify", summary="Suggested category and priority (nothing is saved)")
def classify(body: TextIn, db: DB, _: User = CanCreate):
    return svc.classify_grievance(db, body.text)


@router.post("/grievances", status_code=201, summary="Log a grievance (optionally anonymous)")
def log_grievance(body: GrievanceIn, request: Request, db: DB, user: User = CanCreate):
    if body.anonymous:
        audit.anonymise_request(request)
    c = svc.classify_grievance(db, f"{body.subject}. {body.description}")
    n = (db.scalar(select(func.max(Grievance.id))) or 0) + 1
    g = Grievance(reference=f"GRV-{n:04d}", employee_id=None if body.anonymous else user.employee_id, anonymous=body.anonymous,
                  reporter_key=svc.private_key("grievance", user.id), subject=body.subject, description=body.description,
                  category=c["category"], priority=c["priority"], classified_by=c["method"], confidence=c["confidence"], suggestion=c)
    db.add(g)
    db.flush()
    hr_users = db.scalars(select(User).where(User.role == "hr", User.is_active.is_(True))).all()
    notifications.notify(db, {u.id for u in hr_users} - {user.id}, f"New grievance {g.reference} ({g.priority} priority)",
                         f"{g.category.replace('_', ' ').title()}: {g.subject}", link="/employee-relations/grievances",
                         category="warning" if g.priority == "high" else "info", email=g.priority == "high")
    db.commit()
    return grievance_out(g, hr=False)


@router.get("/grievances", summary="HR: all grievances; everyone else: the ones you logged")
def grievances(db: DB, user: User = CanView, status: str | None = Query(None, max_length=20), category: str | None = Query(None, max_length=40),
               mine: bool = False):
    hr = is_hr(db, user) and not mine
    stmt = select(Grievance)
    if not hr:
        stmt = stmt.where(Grievance.reporter_key == svc.private_key("grievance", user.id))
    if status:
        stmt = stmt.where(Grievance.status == status)
    if category:
        stmt = stmt.where(Grievance.category == category)
    rows = db.scalars(stmt.order_by(Grievance.created_at.desc()).limit(500)).unique().all()
    order = {"high": 0, "medium": 1, "low": 2}
    if hr:
        rows = sorted(rows, key=lambda g: (g.status in ("resolved", "closed"), order.get(g.priority, 3), -g.id))
    return [grievance_out(g, hr=hr) for g in rows]


def _grievance(db, user: User, gid: int) -> tuple[Grievance, bool]:
    g = db.get(Grievance, gid)
    hr = is_hr(db, user)
    if g is None or (not hr and g.reporter_key != svc.private_key("grievance", user.id)):
        raise NotFoundError("Grievance not found")
    return g, hr


@router.get("/grievances/{gid}")
def grievance(gid: int, db: DB, user: User = CanView):
    g, hr = _grievance(db, user, gid)
    return grievance_out(g, hr=hr)


class GrievanceUpdate(BaseModel):
    category: str | None = Field(None, pattern="^(" + "|".join(svc.CATEGORIES) + ")$")
    priority: str | None = Field(None, pattern="^(high|medium|low)$")
    status: str | None = Field(None, pattern="^(open|in_progress|resolved|closed)$")
    assigned_to_id: int | None = None
    resolution: LongText | None = None


@router.patch("/grievances/{gid}", summary="HR: override category/priority (teaches the classifier), assign, resolve")
def update_grievance(gid: int, body: GrievanceUpdate, db: DB, user: User = CanUpdate):
    g = db.get(Grievance, gid)
    if g is None:
        raise NotFoundError("Grievance not found")
    data = body.model_dump(exclude_unset=True)
    check_assignee(db, data.get("assigned_to_id"), hr_only=True)
    if data.get("status") in ("resolved", "closed") and not (data.get("resolution") or g.resolution):
        raise AppError("Write the resolution before resolving.", code="resolution_required")
    overridden = any(k in data and data[k] and data[k] != getattr(g, k) for k in ("category", "priority"))
    for k, v in data.items():
        if v is not None or k == "assigned_to_id":
            setattr(g, k, v)
    if overridden:
        g.classified_by = "hr"
        db.add(GrievanceExample(text=f"{g.subject}. {g.description}", category=g.category, priority=g.priority, source="hr"))
    if data.get("status") in ("resolved", "closed") and not g.resolved_at:
        g.resolved_at = utcnow()
    if data.get("status") and not g.anonymous and g.employee_id:
        reporter = db.scalar(select(User).where(User.employee_id == g.employee_id))
        if reporter:
            notifications.notify(db, [reporter.id], f"Grievance {g.reference}: {g.status.replace('_', ' ')}", g.subject,
                                 link="/employee-relations/grievances", category="info", email=False)
    db.commit()
    return grievance_out(g, hr=True)


class GNoteIn(BaseModel):
    body: LongText = Field(min_length=1)
    internal: bool = False


@router.post("/grievances/{gid}/notes", status_code=201)
def grievance_note(gid: int, body: GNoteIn, request: Request, db: DB, user: User = CanView):
    g, hr = _grievance(db, user, gid)
    if not hr and not has_permission(db, user.role, M, Action.CREATE):
        raise PermissionDeniedError("You can't add notes.")
    hidden = g.anonymous and not hr  # an anonymous reporter stays anonymous in the conversation too
    if hidden:
        audit.anonymise_request(request)
    db.add(GrievanceNote(grievance_id=g.id, author_id=None if hidden else user.id, body=body.body, internal=body.internal and hr))
    db.commit()
    db.refresh(g)
    return grievance_out(g, hr=hr)


# =========================================================================================
# Feedback (6.2) & engagement events (6.4)
# =========================================================================================
def feedback_out(f: Feedback, show_giver: bool = True) -> dict:
    return {"id": f.id, "employee": emp_mini(f.employee), "kind": f.kind, "text": f.text, "shared": f.shared, "created_at": f.created_at,
            "giver": f.giver.full_name if f.giver and show_giver else None}


@router.get("/feedback", summary="Feedback about you (shared), that you gave, or about your team")
def feedback(db: DB, user: User = CanView, view: str = Query("received", pattern="^(received|given|team)$"), employee_id: int | None = None):
    stmt = select(Feedback)
    if view == "given":
        stmt = stmt.where(Feedback.giver_id == user.id)
    elif view == "team":
        ids = team_ids(db, user)
        if ids is not None and not is_staff(db, user):
            raise PermissionDeniedError("This is for HR and managers.")
        stmt = stmt.where(Feedback.employee_id != user.employee_id) if user.employee_id else stmt
        if ids is not None:
            stmt = stmt.where(Feedback.employee_id.in_(ids or {-1}))
        if employee_id:
            stmt = stmt.where(Feedback.employee_id == employee_id)
    else:
        stmt = stmt.where(Feedback.employee_id == me(user), Feedback.shared.is_(True))
    return [feedback_out(f) for f in db.scalars(stmt.order_by(Feedback.created_at.desc()).limit(300)).unique()]


class FeedbackIn(BaseModel):
    employee_id: int
    kind: str = Field(pattern="^(praise|improvement|general)$")
    text: LongText = Field(min_length=3)
    shared: bool = True


@router.post("/feedback", status_code=201)
def give_feedback(body: FeedbackIn, db: DB, user: User = CanCreate):
    emp = db.get(Employee, body.employee_id)
    if emp is None or emp.status == EmployeeStatus.EXITED:
        raise NotFoundError("Employee not found")
    if body.employee_id == user.employee_id:
        raise AppError("You can't give feedback to yourself.", code="self")
    f = Feedback(employee_id=emp.id, giver_id=user.id, kind=body.kind, text=body.text, shared=body.shared)
    db.add(f)
    if body.shared:
        u = db.scalar(select(User).where(User.employee_id == emp.id))
        if u:
            notifications.notify(db, [u.id], f"New {body.kind} feedback from {user.full_name}", body.text[:140],
                                 link="/employee-relations/engagement", category="success" if body.kind == "praise" else "info", email=False)
    db.commit()
    return feedback_out(f)


@router.get("/colleagues", summary="Find active employees by name or code (to give feedback to, invite, ...)")
def colleagues(db: DB, _: User = CanView, q: str | None = Query(None, max_length=100), limit: int = Query(100, ge=1, le=200)):
    stmt = name_search(select(Employee).where(Employee.status != EmployeeStatus.EXITED, Employee.anonymized.is_(False)), q)
    rows, meta = paged(db, stmt.order_by(Employee.first_name, Employee.last_name, Employee.id), 1, limit)
    return {"items": [emp_mini(e) for e in rows], "total": meta["total"]}


def event_out(e: EngagementEvent, user: User, hr: bool) -> dict:
    mine = next((p.rsvp for p in e.participants if p.employee_id == user.employee_id), None)
    return {"id": e.id, "title": e.title, "description": e.description, "event_date": e.event_date, "location": e.location, "budget": e.budget if hr else None,
            "status": e.status, "going": sum(1 for p in e.participants if p.rsvp == "yes"), "maybe": sum(1 for p in e.participants if p.rsvp == "maybe"),
            "my_rsvp": mine}


@router.get("/events")
def events(db: DB, user: User = CanView):
    hr = is_hr(db, user)
    return [event_out(e, user, hr) for e in db.scalars(select(EngagementEvent).order_by(EngagementEvent.event_date.desc()).limit(100)).unique()]


class EventIn(BaseModel):
    title: SafeStr = Field(max_length=150)
    description: LongText = ""
    event_date: date
    location: SafeStr | None = None
    budget: float | None = Field(None, ge=0, le=1_000_000_000)
    status: str = Field("planned", pattern="^(planned|done|cancelled)$")


@router.post("/events", status_code=201)
def create_event(body: EventIn, db: DB, user: User = CanUpdate):
    e = EngagementEvent(**body.model_dump(), owner_id=user.id)
    db.add(e)
    db.commit()
    return event_out(e, user, True)


@router.put("/events/{event_id}")
def update_event(event_id: int, body: EventIn, db: DB, user: User = CanUpdate):
    e = db.get(EngagementEvent, event_id)
    if e is None:
        raise NotFoundError("Event not found")
    for k, v in body.model_dump().items():
        setattr(e, k, v)
    db.commit()
    return event_out(e, user, True)


class RsvpIn(BaseModel):
    rsvp: str = Field(pattern="^(yes|no|maybe)$")


@router.post("/events/{event_id}/rsvp")
def rsvp(event_id: int, body: RsvpIn, db: DB, user: User = CanCreate):
    e = db.get(EngagementEvent, event_id)
    if e is None or e.status != "planned":
        raise AppError("RSVP is closed for this event.", code="closed")
    emp_id = me(user)
    p = next((p for p in e.participants if p.employee_id == emp_id), None)
    if p:
        p.rsvp = body.rsvp
    else:
        e.participants.append(EventParticipant(employee_id=emp_id, rsvp=body.rsvp))
    db.commit()
    return event_out(e, user, is_hr(db, user))


# =========================================================================================
# KPIs (6.11), appraisal cycles and reviews (6.5, 6.6)
# =========================================================================================
def kpi_out(k: KpiDefinition) -> dict:
    return {"id": k.id, "designation": {"id": k.designation_id, "name": k.designation.name}, "name": k.name, "description": k.description,
            "target": k.target, "weight": k.weight, "is_active": k.is_active}


@router.get("/kpis")
def kpis(db: DB, _: User = CanView, designation_id: int | None = None):
    stmt = select(KpiDefinition)
    if designation_id:
        stmt = stmt.where(KpiDefinition.designation_id == designation_id)
    return [kpi_out(k) for k in db.scalars(stmt.order_by(KpiDefinition.designation_id, KpiDefinition.id)).unique()]


class KpiIn(BaseModel):
    designation_id: int
    name: SafeStr = Field(max_length=150)
    description: LongText = ""
    target: SafeStr = Field("", max_length=150)
    weight: float = Field(1, gt=0, le=100)
    is_active: bool = True


@router.post("/kpis", status_code=201)
def add_kpi(body: KpiIn, db: DB, _: User = CanUpdate):
    if not db.get(Designation, body.designation_id):
        raise NotFoundError("Role not found")
    k = KpiDefinition(**body.model_dump())
    db.add(k)
    db.commit()
    return kpi_out(k)


@router.put("/kpis/{kpi_id}")
def update_kpi(kpi_id: int, body: KpiIn, db: DB, _: User = CanUpdate):
    k = db.get(KpiDefinition, kpi_id)
    if k is None:
        raise NotFoundError("KPI not found")
    for key, v in body.model_dump().items():
        setattr(k, key, v)
    db.commit()
    return kpi_out(k)


def cycle_out(db, c: AppraisalCycle, *, hr: bool = True) -> dict:
    """Progress and the spread of ratings are for HR."""
    out = {"id": c.id, "name": c.name, "period_start": c.period_start, "period_end": c.period_end, "status": c.status, "weights": c.weights,
           "bands": c.bands, "competencies": c.competencies}
    if hr:
        counts = dict(db.execute(select(Appraisal.status, func.count()).where(Appraisal.cycle_id == c.id).group_by(Appraisal.status)).all())
        dist = dict(db.execute(select(Appraisal.rating, func.count()).where(Appraisal.cycle_id == c.id, Appraisal.rating.is_not(None))
                               .group_by(Appraisal.rating)).all())
        out.update({"total": sum(counts.values()), "counts": counts,
                    "distribution": [{"label": b["label"], "count": dist.get(b["label"], 0)} for b in c.bands]})
    return out


@router.get("/cycles")
def cycles(db: DB, user: User = CanView):
    hr = is_hr(db, user)
    return [cycle_out(db, c, hr=hr) for c in db.scalars(select(AppraisalCycle).order_by(AppraisalCycle.period_end.desc())).unique()]


class Band(BaseModel):
    min: float = Field(ge=0, le=5)
    label: SafeStr = Field(max_length=40)
    increment: float = Field(0, ge=0, le=100)


class CycleIn(BaseModel):
    name: SafeStr = Field(max_length=120)
    period_start: date
    period_end: date
    weights: dict[str, float] = Field(default_factory=lambda: dict(svc.DEFAULT_WEIGHTS), max_length=10)
    bands: list[Band] = Field(default_factory=lambda: [Band(**b) for b in svc.DEFAULT_BANDS], max_length=12)
    competencies: list[SafeStr] = Field(default_factory=lambda: list(svc.DEFAULT_COMPETENCIES), max_length=12)


def _save_cycle(c: AppraisalCycle, body: CycleIn) -> None:
    if body.period_end <= body.period_start:
        raise AppError("The period must end after it starts.", code="bad_dates")
    weights = {**svc.DEFAULT_WEIGHTS, **{k: float(v) for k, v in body.weights.items() if k in svc.DEFAULT_WEIGHTS}}
    bands = [b.model_dump() for b in body.bands]
    svc.validate_weights(weights, bands)
    c.name, c.period_start, c.period_end, c.weights, c.competencies = body.name, body.period_start, body.period_end, weights, body.competencies
    c.bands = sorted(bands, key=lambda b: -b["min"])


@router.post("/cycles", status_code=201)
def create_cycle(body: CycleIn, db: DB, user: User = CanUpdate):
    if db.scalar(select(AppraisalCycle.id).where(AppraisalCycle.name == body.name)):
        raise ConflictError("A cycle with this name exists.")
    c = AppraisalCycle(created_by_id=user.id)
    _save_cycle(c, body)
    db.add(c)
    db.commit()
    return cycle_out(db, c)


@router.put("/cycles/{cycle_id}", summary="Edit a draft cycle (weights and bands are locked once launched)")
def update_cycle(cycle_id: int, body: CycleIn, db: DB, _: User = CanUpdate):
    c = db.get(AppraisalCycle, cycle_id)
    if c is None:
        raise NotFoundError("Cycle not found")
    if c.status != "draft":
        raise AppError("Only draft cycles can be edited.", code="locked")
    _save_cycle(c, body)
    db.commit()
    return cycle_out(db, c)


@router.post("/cycles/{cycle_id}/launch", summary="Start self reviews for every active employee")
def launch(cycle_id: int, db: DB, user: User = CanUpdate):
    c = db.get(AppraisalCycle, cycle_id)
    if c is None:
        raise NotFoundError("Cycle not found")
    if c.status != "draft":
        raise AppError("This cycle has already been launched.", code="bad_status")
    kpis_by_role = defaultdict(list)
    for k in db.scalars(select(KpiDefinition).where(KpiDefinition.is_active.is_(True))).unique():
        kpis_by_role[k.designation_id].append({"id": k.id, "name": k.name, "target": k.target, "weight": k.weight})
    emps = db.scalars(select(Employee).where(Employee.status != EmployeeStatus.EXITED, Employee.anonymized.is_(False),
                                             Employee.joining_date <= c.period_end)).unique().all()
    db.add_all([Appraisal(cycle_id=c.id, employee_id=e.id, reviewer_employee_id=e.manager_id, kpis=kpis_by_role.get(e.designation_id, []),
                          status="self_review") for e in emps])
    c.status = "active"
    invited = {e.id for e in emps}
    logins = db.execute(select(User.id, User.employee_id).where(User.employee_id.is_not(None), User.is_active.is_(True))).all()
    notifications.notify(db, {uid for uid, eid in logins if eid in invited} - {user.id}, f"Appraisal: {c.name}", "Please complete your self review.",
                         link="/employee-relations/appraisals", category="info", email=False)
    db.commit()
    return cycle_out(db, c)


@router.post("/cycles/{cycle_id}/close")
def close_cycle(cycle_id: int, db: DB, _: User = CanUpdate):
    c = db.get(AppraisalCycle, cycle_id)
    if c is None or c.status != "active":
        raise AppError("Only active cycles can be closed.", code="bad_status")
    open_ = db.scalar(select(func.count()).select_from(Appraisal).where(Appraisal.cycle_id == c.id, Appraisal.status != "completed")) or 0
    c.status = "closed"
    db.commit()
    return {**cycle_out(db, c), "incomplete": open_}


def appraisal_out(a: Appraisal, *, viewer: str) -> dict:
    """viewer: self | manager | hr. The employee sees the manager's scores only once the review is completed."""
    out = {"id": a.id, "cycle": {"id": a.cycle_id, "name": a.cycle.name, "status": a.cycle.status, "competencies": a.cycle.competencies,
                                 "weights": a.cycle.weights}, "employee": emp_mini(a.employee),
           "reviewer": emp_mini(a.reviewer), "kpis": a.kpis, "status": a.status, "self_scores": a.self_scores, "self_comments": a.self_comments,
           "self_submitted_at": a.self_submitted_at, "manager_submitted_at": a.manager_submitted_at}
    if viewer != "self" or a.status == "completed":
        out.update({"manager_scores": a.manager_scores, "competency_scores": a.competency_scores, "manager_comments": a.manager_comments,
                    "score": a.score, "rating": a.rating, "breakdown": a.breakdown})
    return out


@router.get("/appraisals", summary="scope=mine | team (you are the reviewer) | all (HR)")
def appraisals(db: DB, user: User = CanView, scope: str = Query("mine", pattern="^(mine|team|all)$"), cycle_id: int | None = None,
               status: str | None = Query(None, max_length=20), q: str | None = Query(None, max_length=100),
               current: bool = Query(False, description="Only active cycles, without your own appraisal, reviews to do first"),
               page: int = Query(1, ge=1, le=100_000), page_size: int = Query(50, ge=1, le=100)):
    stmt = select(Appraisal).join(AppraisalCycle).join(Employee, Employee.id == Appraisal.employee_id)
    if scope == "all":
        if not is_hr(db, user):
            raise PermissionDeniedError("Only HR sees all appraisals.")
        viewer = "hr"
    elif scope == "team":
        stmt = stmt.where(Appraisal.reviewer_employee_id == (user.employee_id or -1))
        viewer = "manager"
    else:
        stmt = stmt.where(Appraisal.employee_id == (user.employee_id or -1))
        viewer = "self"
    if cycle_id:
        stmt = stmt.where(Appraisal.cycle_id == cycle_id)
    if status:
        stmt = stmt.where(Appraisal.status == status)
    order = [AppraisalCycle.period_end.desc(), Appraisal.id]
    if current:
        stmt = stmt.where(AppraisalCycle.status == "active", Appraisal.employee_id != (user.employee_id or -1))
        order = [case({"manager_review": 0, "self_review": 1}, value=Appraisal.status, else_=2), Employee.first_name, Employee.last_name, Appraisal.id]
    rows, meta = paged(db, name_search(stmt, q).order_by(*order), page, page_size)
    own = user.employee_id  # HR reads their own appraisal as an employee does: the manager's part only once it is completed
    return {"items": [appraisal_out(a, viewer="self" if a.employee_id == own else viewer) for a in rows], **meta}


def _appraisal(db, user: User, aid: int) -> tuple[Appraisal, str]:
    a = db.get(Appraisal, aid)
    if a is None:
        raise NotFoundError("Appraisal not found")
    if user.employee_id and a.employee_id == user.employee_id:
        return a, "self"  # also for HR: nobody reviews themselves or sees their rating early
    if is_hr(db, user):
        return a, "hr"
    if user.employee_id and a.reviewer_employee_id == user.employee_id:
        return a, "manager"
    raise NotFoundError("Appraisal not found")


@router.get("/appraisals/{aid}")
def appraisal(aid: int, db: DB, user: User = CanView):
    a, viewer = _appraisal(db, user, aid)
    return appraisal_out(a, viewer=viewer)


def _scores(raw: dict, keys: set[str]) -> dict:
    out = {}
    for k, v in raw.items():
        if k not in keys:
            raise AppError("Unknown item in the scores.", code="bad_scores")
        if v is not None:
            if not isinstance(v, (int, float)) or not 1 <= v <= 5:
                raise AppError("Scores are 1 to 5.", code="bad_scores")
            out[k] = float(v)
    return out


class SelfIn(BaseModel):
    scores: dict[str, float | None] = Field(default_factory=dict)
    comments: LongText = ""
    submit: bool = False


@router.post("/appraisals/{aid}/self", summary="Save or submit your self review")
def self_review(aid: int, body: SelfIn, db: DB, user: User = CanCreate):
    a = db.get(Appraisal, aid)
    if a is None or a.employee_id != user.employee_id:
        raise NotFoundError("Appraisal not found")
    if a.cycle.status != "active" or a.status != "self_review":
        raise AppError("Your self review is already submitted.", code="bad_status")
    a.self_scores = _scores(body.scores, {str(k["id"]) for k in a.kpis})
    a.self_comments = body.comments
    if body.submit:
        if a.kpis and len(a.self_scores) < len(a.kpis):
            raise AppError("Rate every KPI before submitting.", code="incomplete")
        a.status, a.self_submitted_at = "manager_review", utcnow()
        reviewer = db.scalar(select(User).where(User.employee_id == a.reviewer_employee_id)) if a.reviewer_employee_id else None
        targets = {reviewer.id} if reviewer else {u.id for u in db.scalars(select(User).where(User.role == "hr", User.is_active.is_(True)))}
        notifications.notify(db, targets, f"Self review submitted: {a.employee.full_name}", a.cycle.name, link="/employee-relations/appraisals",
                             category="info", email=False)
    db.commit()
    return appraisal_out(a, viewer="self")


class ManagerIn(BaseModel):
    scores: dict[str, float | None] = Field(default_factory=dict)
    competency_scores: dict[str, float | None] = Field(default_factory=dict)
    comments: LongText = ""
    submit: bool = False


@router.post("/appraisals/{aid}/manager", summary="Reviewer (or HR): save or submit the manager review; computes the rating")
def manager_review(aid: int, body: ManagerIn, db: DB, user: User = CanView):
    a, viewer = _appraisal(db, user, aid)
    if viewer == "self":
        raise PermissionDeniedError("Your manager completes this part.")
    if viewer == "manager" and not has_permission(db, user.role, M, Action.CREATE):
        raise PermissionDeniedError("You can't review appraisals.")
    if a.cycle.status != "active" or a.status != "manager_review":
        raise AppError("This review is not waiting for the manager." if a.status == "self_review" else "This review is already completed.", code="bad_status")
    a.manager_scores = _scores(body.scores, {str(k["id"]) for k in a.kpis})
    a.competency_scores = _scores(body.competency_scores, set(a.cycle.competencies))
    a.manager_comments = body.comments
    if body.submit:
        if len(a.manager_scores) < len(a.kpis) or len(a.competency_scores) < len(a.cycle.competencies):
            raise AppError("Rate every KPI and competency before submitting.", code="incomplete")
        r = svc.rate(a.kpis, a.self_scores, a.manager_scores, a.competency_scores, a.cycle.weights, a.cycle.bands)
        a.score, a.rating, a.breakdown = r["score"], r["rating"], r
        a.status, a.manager_submitted_at = "completed", utcnow()
        u = db.scalar(select(User).where(User.employee_id == a.employee_id))
        if u:
            notifications.notify(db, [u.id], f"Appraisal completed: {a.cycle.name}", f"Rating: {a.rating}", link="/employee-relations/appraisals",
                                 category="success", email=False)
    db.commit()
    return appraisal_out(a, viewer=viewer)


@router.post("/appraisals/{aid}/reopen", summary="HR: send a completed review back to the manager")
def reopen(aid: int, db: DB, user: User = CanUpdate):
    a = db.get(Appraisal, aid)
    if a is not None and user.employee_id and a.employee_id == user.employee_id:
        raise PermissionDeniedError("Another HR colleague handles your own appraisal.")
    if a is None or a.status != "completed" or a.cycle.status != "active":
        raise AppError("Only completed reviews in an active cycle can be reopened.", code="bad_status")
    a.status, a.score, a.rating = "manager_review", None, None
    db.commit()
    return appraisal_out(a, viewer="hr")


@router.get("/ratings/preview", summary="Compute a rating without saving (for the weights editor)")
def rating_preview(db: DB, _: User = CanView, cycle_id: int = 0, kpi: float = Query(4, ge=1, le=5), competency: float = Query(4, ge=1, le=5),
                   self_score: float = Query(4, ge=1, le=5)):
    c = db.get(AppraisalCycle, cycle_id)
    weights, bands = (c.weights, c.bands) if c else (svc.DEFAULT_WEIGHTS, svc.DEFAULT_BANDS)
    return svc.rate([{"id": 1, "name": "KPI", "weight": 1}], {"1": self_score}, {"1": kpi}, {"c": competency}, weights, bands)


# =========================================================================================
# Increments (6.7)
# =========================================================================================
def inc_out(p: IncrementProposal, *, amounts: bool) -> dict:
    out = {"id": p.id, "employee": emp_mini(p.employee), "percent": p.percent, "effective_date": p.effective_date, "reason": p.reason,
           "status": p.status, "approval_request_id": p.approval_request_id, "applied_at": p.applied_at, "created_at": p.created_at,
           "appraisal_id": p.appraisal_id}
    if amounts:
        out.update({"current_ctc": p.current_ctc, "proposed_ctc": p.proposed_ctc})
    return out


@router.get("/increments")
def increments(db: DB, user: User = CanView, status: str | None = Query(None, max_length=20)):
    hr = is_hr(db, user)
    stmt = select(IncrementProposal)
    if not hr:
        ids = team_ids(db, user) or set()
        stmt = stmt.where(IncrementProposal.employee_id.in_((ids - {user.employee_id}) or {-1})) if is_staff(db, user) \
            else stmt.where(IncrementProposal.employee_id == (user.employee_id or -1), IncrementProposal.status == "approved")
    if status:
        stmt = stmt.where(IncrementProposal.status == status)
    sensitive = has_permission(db, user.role, Module.EMPLOYEES, Action.VIEW_SENSITIVE)
    return [inc_out(p, amounts=sensitive) for p in db.scalars(stmt.order_by(IncrementProposal.created_at.desc()).limit(300)).unique()]


@router.get("/increments/suggestions", summary="Completed appraisals with the % suggested by their rating band")
def suggestions(db: DB, user: User = CanView, cycle_id: int | None = None):
    require_staff(db, user)
    stmt = select(Appraisal).where(Appraisal.status == "completed")
    if cycle_id:
        stmt = stmt.where(Appraisal.cycle_id == cycle_id)
    ids = team_ids(db, user)
    if ids is not None:
        stmt = stmt.where(Appraisal.employee_id.in_((ids - {user.employee_id}) or {-1}))
    proposed = {p.appraisal_id: p.status for p in db.scalars(select(IncrementProposal).where(IncrementProposal.appraisal_id.is_not(None)))}
    return [{"appraisal_id": a.id, "employee": emp_mini(a.employee), "cycle": a.cycle.name, "score": a.score, "rating": a.rating,
             "suggested_percent": (a.breakdown or {}).get("increment"), "proposal_status": proposed.get(a.id)}
            for a in db.scalars(stmt.order_by(Appraisal.score.desc(), Appraisal.id).limit(300)).unique()]


class IncrementIn(BaseModel):
    employee_id: int
    percent: float = Field(ge=-50, le=100)
    effective_date: date
    reason: LongText = ""
    appraisal_id: int | None = None


@router.post("/increments", status_code=201, summary="Propose an increment (increment_approval workflow)")
def propose(body: IncrementIn, db: DB, user: User = CanCreate):
    require_staff(db, user)
    ids = team_ids(db, user)
    emp = db.get(Employee, body.employee_id)
    if emp is None or (ids is not None and emp.id not in ids) or emp.id == user.employee_id:
        raise NotFoundError("Employee not found")
    if body.appraisal_id is not None:
        a = db.get(Appraisal, body.appraisal_id)
        if a is None or a.employee_id != emp.id or a.status != "completed":
            raise NotFoundError("Appraisal not found")
    mgr = db.scalar(select(User).where(User.employee_id == emp.manager_id, User.is_active.is_(True))) if emp.manager_id else None
    p = svc.propose_increment(db, user, emp, body.model_dump(), mgr.id if mgr else None)
    db.commit()
    return inc_out(p, amounts=has_permission(db, user.role, Module.EMPLOYEES, Action.VIEW_SENSITIVE))


@router.post("/increments/{pid}/cancel")
def cancel_increment(pid: int, db: DB, user: User = CanCreate):
    p = db.get(IncrementProposal, pid)
    if p is None or (p.created_by_id != user.id and user.role != "admin"):
        raise NotFoundError("Proposal not found")
    if p.status != "pending":
        raise AppError("Only pending proposals can be cancelled.", code="bad_status")
    if p.approval_request_id:
        approvals.cancel(db, p.approval_request_id, user)  # only the requester or an Admin may withdraw
    p.status = "cancelled"
    db.commit()
    return inc_out(p, amounts=False)


# =========================================================================================
# Cases: issues (6.8), conflicts (6.9), retention (6.10) - HR and managers
# =========================================================================================
def case_out(db, c: ERCase, people: dict[int, Employee] | None = None) -> dict:
    if people is None:
        people = {e.id: e for e in db.scalars(select(Employee).where(Employee.id.in_(c.employee_ids or [-1]))).unique()}
    emps = [people[i] for i in c.employee_ids or [] if i in people]
    return {"id": c.id, "kind": c.kind, "title": c.title, "description": c.description, "employees": [emp_mini(e) for e in emps],
            "priority": c.priority, "status": c.status, "owner": {"id": c.owner.id, "full_name": c.owner.full_name} if c.owner else None,
            "due_date": c.due_date, "overdue": bool(c.due_date and c.due_date < date.today() and c.status not in ("resolved", "closed")),
            "outcome": c.outcome, "created_at": c.created_at,
            "notes": [{"id": n.id, "body": n.body, "author": n.author.full_name if n.author else None, "created_at": n.created_at} for n in c.notes]}


def _visible_case(db, user: User, c: ERCase, ids: set[int] | None = None) -> bool:
    if c.owner_id == user.id or user.role == "admin":
        return True
    about = set(c.employee_ids or [])
    if user.employee_id in about:  # a case about yourself is never shown to you, whatever your role
        return False
    if is_hr(db, user):
        return True
    return bool(about & ((team_ids(db, user) if ids is None else ids) or set()))


@router.get("/cases")
def cases(db: DB, user: User = CanView, kind: str | None = Query(None, max_length=20), status: str | None = Query(None, max_length=20)):
    require_staff(db, user)
    stmt = select(ERCase)
    if kind:
        stmt = stmt.where(ERCase.kind == kind)
    if status:
        stmt = stmt.where(ERCase.status == status)
    ids = team_ids(db, user) or set()
    rows = [c for c in db.scalars(stmt.order_by(ERCase.created_at.desc()).limit(500)).unique() if _visible_case(db, user, c, ids)]
    wanted = {i for c in rows for i in c.employee_ids or []}
    people = {e.id: e for e in db.scalars(select(Employee).where(Employee.id.in_(wanted or {-1}))).unique()}
    return [case_out(db, c, people) for c in rows]


class CaseIn(BaseModel):
    kind: str = Field(pattern="^(issue|conflict|retention)$")
    title: SafeStr = Field(max_length=200)
    description: LongText = ""
    employee_ids: list[int] = Field(default_factory=list, max_length=20)
    priority: str = Field("medium", pattern="^(high|medium|low)$")
    owner_id: int | None = None
    due_date: date | None = None


@router.post("/cases", status_code=201)
def create_case(body: CaseIn, db: DB, user: User = CanCreate):
    require_staff(db, user)
    ids = team_ids(db, user)
    for e in body.employee_ids:
        if db.get(Employee, e) is None or (ids is not None and e not in ids):
            raise NotFoundError("Employee not found")
    check_assignee(db, body.owner_id)
    c = ERCase(**body.model_dump())
    c.owner_id = body.owner_id or user.id
    db.add(c)
    db.commit()
    db.refresh(c)
    return case_out(db, c)


class CaseUpdate(BaseModel):
    status: str | None = Field(None, pattern="^(open|in_progress|resolved|closed)$")
    priority: str | None = Field(None, pattern="^(high|medium|low)$")
    owner_id: int | None = None
    due_date: date | None = None
    outcome: LongText | None = None


@router.patch("/cases/{case_id}")
def update_case(case_id: int, body: CaseUpdate, db: DB, user: User = CanCreate):
    c = db.get(ERCase, case_id)
    if c is None or not _visible_case(db, user, c):
        raise NotFoundError("Case not found")
    data = body.model_dump(exclude_unset=True)
    check_assignee(db, data.get("owner_id"))
    if data.get("status") in ("resolved", "closed") and not (data.get("outcome") or c.outcome):
        raise AppError("Record the outcome before resolving.", code="outcome_required")
    for k, v in data.items():
        if v is not None or k == "due_date":
            setattr(c, k, v)
    db.commit()
    db.refresh(c)
    return case_out(db, c)


class CaseNoteIn(BaseModel):
    body: LongText = Field(min_length=1)


@router.post("/cases/{case_id}/notes", status_code=201)
def case_note(case_id: int, body: CaseNoteIn, db: DB, user: User = CanCreate):
    c = db.get(ERCase, case_id)
    if c is None or not _visible_case(db, user, c):
        raise NotFoundError("Case not found")
    db.add(CaseNote(case_id=c.id, author_id=user.id, body=body.body))
    db.commit()
    db.refresh(c)
    return case_out(db, c)
