"""
Turnaround time (5.2) from timestamps, against targets set by HR (calendar days).

hiring        application created -> candidate moved to Joined
requisition   requisition created -> first candidate joined
onboarding    joiner record created -> onboarding completed
approvals     request submitted -> approved or rejected
grievances    reported -> resolved (HR and Admin only; nothing personal is read)
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.approval import ApprovalRequest, ApprovalStatus, ApprovalWorkflow
from app.models.employee import Department, Employee
from app.models.onboarding import Onboarding, OnboardingStatus
from app.models.recruitment import Application, ApplicationStageHistory, Job, JobStatus, Stage
from app.models.relations import Grievance
from app.models.user import User
from app.services.analytics import data as D
from app.services.analytics.settings import PROCESSES

NO_SITE = {"hiring", "requisition"}  # jobs have no site, so the site filter can't apply


def _utc(v: datetime | None) -> datetime | None:
    return v.replace(tzinfo=timezone.utc) if v is not None and v.tzinfo is None else v


def _row(start, end, group: str, *, open_: bool, ref: str = "") -> dict:
    return {"start": _utc(start), "end": _utc(end), "group": group, "open": open_, "ref": ref}


def _job_scope(stmt, f: D.Filters, user: User | None):
    if f.department_id is not None:
        stmt = stmt.where(Job.department_id == f.department_id)
    if f.ids is not None:  # managers: their own requisitions
        uid = user.id if user else -1
        stmt = stmt.where(or_(Job.hiring_manager_id == uid, Job.created_by_id == uid))
    return stmt


def _employee_scope(stmt, f: D.Filters):
    """Filters for a statement that already selects from Employee."""
    if f.ids is not None:
        stmt = stmt.where(Employee.id.in_(f.ids or {-1}))
    if f.department_id is not None:
        stmt = stmt.where(Employee.department_id == f.department_id)
    if f.site_id is not None:
        stmt = stmt.where(Employee.site_id == f.site_id)
    return stmt


def hiring(db: Session, f: D.Filters, user: User | None) -> list[dict]:
    joined = dict(db.execute(select(ApplicationStageHistory.application_id, ApplicationStageHistory.changed_at)
                             .where(ApplicationStageHistory.to_stage == Stage.JOINED).order_by(ApplicationStageHistory.changed_at.desc())).all())
    stmt = (select(Application.id, Application.created_at, Application.stage, Application.stage_changed_at, Job.status, Job.title, Department.name)
            .join(Job, Application.job_id == Job.id).outerjoin(Department, Job.department_id == Department.id))
    out = []
    for aid, created, stage, changed, job_status, title, dept in db.execute(_job_scope(stmt, f, user)):
        if stage == Stage.JOINED:
            out.append(_row(created, joined.get(aid) or changed, dept or "Unassigned", open_=False, ref=title))
        elif stage != Stage.REJECTED and job_status == JobStatus.OPEN:
            out.append(_row(created, None, dept or "Unassigned", open_=True, ref=title))
    return out


def requisition(db: Session, f: D.Filters, user: User | None) -> list[dict]:
    first: dict[int, datetime] = {}
    for job_id, at in db.execute(select(Application.job_id, ApplicationStageHistory.changed_at).join(Application, ApplicationStageHistory.application_id == Application.id)
                                 .where(ApplicationStageHistory.to_stage == Stage.JOINED).order_by(ApplicationStageHistory.changed_at)):
        first.setdefault(job_id, at)
    stmt = select(Job.id, Job.created_at, Job.status, Job.code, Job.title, Department.name).outerjoin(Department, Job.department_id == Department.id)
    out = []
    for jid, created, status, code, title, dept in db.execute(_job_scope(stmt, f, user)):
        if jid in first:
            out.append(_row(created, first[jid], dept or "Unassigned", open_=False, ref=f"{code} {title}"))
        elif status in (JobStatus.OPEN, JobStatus.PENDING_APPROVAL):
            out.append(_row(created, None, dept or "Unassigned", open_=True, ref=f"{code} {title}"))
    return out


def onboarding(db: Session, f: D.Filters, user: User | None) -> list[dict]:
    stmt = (select(Onboarding.created_at, Onboarding.completed_at, Onboarding.status, Onboarding.full_name, Department.name)
            .outerjoin(Department, Onboarding.department_id == Department.id).where(Onboarding.status != OnboardingStatus.CANCELLED))
    if f.ids is not None:
        stmt = stmt.where(or_(Onboarding.employee_id.in_(f.ids or {-1}), Onboarding.manager_id.in_(f.ids or {-1})))
    if f.department_id is not None:
        stmt = stmt.where(Onboarding.department_id == f.department_id)
    if f.site_id is not None:
        stmt = stmt.where(Onboarding.site_id == f.site_id)
    return [_row(created, done, dept or "Unassigned", open_=status == OnboardingStatus.IN_PROGRESS, ref=name)
            for created, done, status, name, dept in db.execute(stmt) if done is not None or status == OnboardingStatus.IN_PROGRESS]


def approvals(db: Session, f: D.Filters, user: User | None) -> list[dict]:
    stmt = (select(ApprovalRequest.created_at, ApprovalRequest.completed_at, ApprovalRequest.status, ApprovalRequest.title, ApprovalWorkflow.name)
            .join(ApprovalWorkflow, ApprovalRequest.workflow_id == ApprovalWorkflow.id).where(ApprovalRequest.status != ApprovalStatus.CANCELLED))
    if f.narrowed:
        stmt = stmt.join(User, ApprovalRequest.requested_by_id == User.id).join(Employee, User.employee_id == Employee.id)
        stmt = _employee_scope(stmt, f)
    return [_row(created, done, flow, open_=status == ApprovalStatus.PENDING, ref=title)
            for created, done, status, title, flow in db.execute(stmt) if done is not None or status == ApprovalStatus.PENDING]


def grievances(db: Session, f: D.Filters, user: User | None) -> list[dict]:
    stmt = select(Grievance.created_at, Grievance.resolved_at, Grievance.status, Grievance.priority, Grievance.reference)
    if f.narrowed:  # anonymous grievances have no department or site
        stmt = _employee_scope(stmt.join(Employee, Grievance.employee_id == Employee.id), f)
    return [_row(created, done, f"{priority.title()} priority", open_=status in ("open", "in_progress"), ref=ref)
            for created, done, status, priority, ref in db.execute(stmt) if done is not None or status in ("open", "in_progress")]


LOADERS = {"hiring": hiring, "requisition": requisition, "onboarding": onboarding, "approvals": approvals, "grievances": grievances}


def processes_for(f: D.Filters) -> list[str]:
    """Grievances are confidential: only people who see everyone (HR, Admin) get their turnaround."""
    return [k for k in PROCESSES if k != "grievances" or f.ids is None]


def stats(rows: list[dict], target: float, f: D.Filters, now: datetime) -> dict:
    """Closed cases that ended inside the range, and everything still open now."""
    import statistics

    closed = [r for r in rows if r["end"] is not None and f.start <= r["end"].date() <= f.end]
    spans = [max(0.0, D.days(r["end"] - r["start"])) for r in closed]
    open_rows = [r for r in rows if r["open"]]
    ages = [max(0.0, D.days(now - r["start"])) for r in open_rows]
    ordered = sorted(spans)
    groups: dict[str, list[float]] = defaultdict(list)
    months: dict[str, list[float]] = defaultdict(list)
    for r, v in zip(closed, spans):
        groups[r["group"]].append(v)
        months[D.month_start(r["end"].date()).isoformat()].append(v)
    overdue = sorted(({"ref": r["ref"], "group": r["group"], "days": round(a, 1)} for r, a in zip(open_rows, ages) if a > target), key=lambda x: -x["days"])
    mean = lambda xs: round(sum(xs) / len(xs), 1) if xs else None  # noqa: E731
    within = sum(1 for v in spans if v <= target)
    return {"target": target, "closed": len(spans), "average": mean(spans), "median": round(statistics.median(spans), 1) if spans else None,
            "p90": round(ordered[min(len(ordered) - 1, int(0.9 * len(ordered)))], 1) if ordered else None, "within_target": D.pct(within, len(spans), 0),
            "open": len(open_rows), "overdue": len(overdue), "oldest": round(max(ages), 1) if ages else None, "overdue_items": overdue[:10],
            "groups": sorted(({"name": k, "closed": len(v), "average": mean(v), "within_target": D.pct(sum(1 for x in v if x <= target), len(v), 0)}
                              for k, v in groups.items()), key=lambda g: -(g["average"] or 0)),
            "trend": [mean(months.get(m.isoformat(), [])) for m in f.months]}


def stage_days(db: Session, f: D.Filters, user: User | None) -> list[dict]:
    """Average days candidates spend in each pipeline stage (moves inside the range)."""
    stmt = (select(ApplicationStageHistory.application_id, ApplicationStageHistory.to_stage, ApplicationStageHistory.changed_at)
            .join(Application, ApplicationStageHistory.application_id == Application.id).join(Job, Application.job_id == Job.id)
            .order_by(ApplicationStageHistory.application_id, ApplicationStageHistory.changed_at, ApplicationStageHistory.id))
    spent: dict[str, list[float]] = defaultdict(list)
    previous = None
    for aid, stage, at in db.execute(_job_scope(stmt, f, user)):
        at = _utc(at)
        if previous and previous[0] == aid and f.start <= at.date() <= f.end:
            spent[previous[1]].append(max(0.0, D.days(at - previous[2])))
        previous = (aid, stage, at)
    order = [Stage.APPLIED, Stage.SCREENED, Stage.INTERVIEW, Stage.OFFER]
    return [{"stage": s.value.title(), "days": round(sum(spent[s]) / len(spent[s]), 1), "moves": len(spent[s])} for s in order if spent.get(s)]


def compute(db: Session, f: D.Filters, targets: dict, user: User | None = None, now: datetime | None = None) -> dict:
    now = now or utcnow()
    items = [{"key": k, "label": PROCESSES[k], **stats(LOADERS[k](db, f, user), float(targets[k]), f, now),
              "note": "The site filter doesn't apply here." if f.site_id is not None and k in NO_SITE else ""} for k in processes_for(f)]
    return {"labels": [D.label(m) for m in f.months], "processes": items, "stages": stage_days(db, f, user)}


def average(db: Session, key: str, f: D.Filters, user: User | None = None) -> float | None:
    return stats(LOADERS[key](db, f, user), 0, f, utcnow())["average"]
