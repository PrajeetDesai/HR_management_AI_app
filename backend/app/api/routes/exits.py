"""Exit management API (module compliance_exit)."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import contains_eager, lazyload

from app.api.deps import DB, UPLOAD_BODY, require_permission
from app.api.routes.payroll.common import CanExportCompliance, CanUpdateCompliance, emp_mini, name_search
from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module, Role
from app.models.employee import Designation, Employee, EmployeeStatus
from app.models.exits import (
    Contractor, ContractorDocument, ExitCase, ExitClearance, ExitInterview, ExitStatus, FnfStatus, KTDocument, KTItem, LabourLawUpdate,
)
from app.models.misc import EmployeeDocument
from app.models.payroll import LeaveType
from app.models.user import User
from app.schemas.common import LongText, Message, SafeStr
from app.services import app_settings, audit, choices, documents
from app.services import exits as svc
from app.services.access_scope import visible_employee_ids
from app.services.paging import PageNo, PageSize, paged
from app.services.permissions import has_permission

M = Module.COMPLIANCE_EXIT
CanView = Depends(require_permission(M, Action.VIEW))
CanDelete = Depends(require_permission(M, Action.DELETE))
router = APIRouter(prefix="/exit", tags=["Exit management"])
settings_router = APIRouter(prefix="/settings", tags=["Settings"])
NO_STORE = {"Cache-Control": "no-store"}


def is_hr(db, user: User) -> bool:
    return user.role in (Role.ADMIN, Role.HR) and has_permission(db, user.role, M, Action.UPDATE)


def is_interview_reader(user: User) -> bool:
    """Exit interview answers: HR and Admin only, whatever the permission matrix says."""
    return user.role in (Role.ADMIN, Role.HR)


def is_own(user: User, case: ExitCase) -> bool:
    return user.employee_id is not None and user.employee_id == case.employee_id


def get_case(db, user: User, exit_id: int) -> ExitCase:
    case = db.get(ExitCase, exit_id)
    ids = visible_employee_ids(db, user)
    if case is None or (ids is not None and case.employee_id not in ids):
        raise NotFoundError("Exit not found")
    return case


def is_line_manager(db, user: User, case: ExitCase) -> bool:
    return (not is_own(user, case) and user.role == Role.MANAGER and has_permission(db, user.role, M, Action.APPROVE)
            and case.employee_id in (visible_employee_ids(db, user) or set()))


def can_clear(db, user: User, c: ExitClearance) -> bool:
    if is_own(user, c.exit):
        return False
    return is_hr(db, user) or c.assignee_id == user.id or (c.department == "manager" and is_line_manager(db, user, c.exit))


def can_kt(db, user: User, case: ExitCase) -> bool:
    return is_own(user, case) or is_hr(db, user) or is_line_manager(db, user, case)


def clearance_out(db, c: ExitClearance, user: User, *, with_employee: bool = False) -> dict:
    edit = can_clear(db, user, c)
    out = {"id": c.id, "exit_id": c.exit_id, "department": c.department, "items": c.items, "status": c.status,
           "assignee": {"id": c.assignee.id, "full_name": c.assignee.full_name} if c.assignee else None, "remarks": c.remarks,
           "recovery_amount": c.recovery_amount if edit else None,
           "cleared_by": c.cleared_by.full_name if c.cleared_by else None, "cleared_at": c.cleared_at, "can_edit": edit}
    if with_employee:
        out |= {"employee": emp_mini(c.exit.employee), "last_working_day": c.exit.last_working_day}
    return out


def kt_out(i: KTItem) -> dict:
    return {"id": i.id, "title": i.title, "description": i.description, "status": i.status, "due_date": i.due_date, "recipient": emp_mini(i.recipient),
            "documents": [{"id": d.id, "name": d.original_filename, "size_bytes": d.size_bytes} for d in i.documents]}


def settlement_out(s) -> dict:
    return {"id": s.id, "status": s.status, "earnings": s.earnings, "deductions": s.deductions, "manual": s.manual, "calculation": s.calculation,
            "total_earnings": s.total_earnings, "total_deductions": s.total_deductions, "net": s.net, "computed_at": s.computed_at,
            "approval_request_id": s.approval_request_id, "approved_at": s.approved_at, "paid_on": s.paid_on, "payment_reference": s.payment_reference}


def case_row(c: ExitCase) -> dict:
    return {"id": c.id, "employee": emp_mini(c.employee), "designation": c.employee.designation.name if c.employee.designation else None,
            "kind": c.kind, "kind_label": svc.KINDS[c.kind], "status": c.status, "resignation_date": c.resignation_date, "notice_days": c.notice_days,
            "policy_last_day": c.policy_last_day, "requested_last_day": c.requested_last_day, "last_working_day": c.last_working_day,
            "notice_waived": c.notice_waived, "days_short": svc.notice_shortfall(c),
            "clearance_done": sum(1 for x in c.clearances if x.status == "cleared"), "clearance_total": len(c.clearances),
            "kt_done": sum(1 for k in c.kt_items if k.status == "done"), "kt_total": len(c.kt_items), "interview_done": c.interview is not None,
            "settlement_status": c.settlement.status if c.settlement else None, "approval_request_id": c.approval_request_id}


def case_out(db, c: ExitCase, user: User) -> dict:
    hr, own = is_hr(db, user), is_own(user, c)
    manage = hr and not own
    s = c.settlement
    docs = {d.id: d for d in db.scalars(select(EmployeeDocument).where(EmployeeDocument.id.in_([x.document_id for x in c.letters if x.document_id] or [-1])))}
    return case_row(c) | {
        "reason": c.reason, "gratuity_min_waived": c.gratuity_min_waived,
        "direct_reports": db.scalar(select(func.count()).select_from(Employee).where(Employee.manager_id == c.employee_id,
                                                                                     Employee.status != EmployeeStatus.EXITED)) if hr else 0,
        "events": [{"at": e.at, "title": e.title, "text": e.text, "tone": e.tone, "icon": e.icon, "actor": e.actor} for e in c.events],
        "clearances": [clearance_out(db, x, user) for x in c.clearances],
        "kt_items": [kt_out(i) for i in c.kt_items],
        "letters": [{"id": x.id, "kind": x.kind, "filename": docs[x.document_id].original_filename if x.document_id in docs else None,
                     "generated_at": x.updated_at} for x in c.letters] if hr or own else [],
        # Amounts: HR/Admin always, the employee once it is approved. Managers never see them.
        "settlement": settlement_out(s) if s and (manage or (own and s.status == FnfStatus.APPROVED)) else None,
        "can": {"manage": manage, "kt": can_kt(db, user, c), "interview": own or manage, "read_interview": is_interview_reader(user),
                "withdraw": (own and c.status == ExitStatus.PENDING) or (manage and c.status == ExitStatus.NOTICE)},
        "is_own": own,
    }


def _need_hr(db, user: User, case: ExitCase | None = None) -> None:
    if not is_hr(db, user):
        raise PermissionDeniedError("This is for HR.")
    if case is not None and is_own(user, case):
        raise PermissionDeniedError("You can't manage your own exit.")


# =========================================================================================
# Cases (7.7)
# =========================================================================================
@router.get("/meta", summary="Reasons, rating topics, exit kinds")
def meta(_: User = CanView):
    return {"kinds": svc.KINDS, "reasons": svc.REASONS, "rating_topics": svc.RATING_TOPICS, "letters": svc.LETTER_TITLES, "departments": list(svc.DEPARTMENTS)}


@router.get("/cases", summary="Exits you can see, latest last working day first")
def cases(db: DB, user: User = CanView, status: str | None = Query(None, max_length=12), search: SafeStr | None = Query(None, max_length=80),
          page: PageNo = 1, page_size: PageSize = 20):
    stmt = select(ExitCase).order_by(ExitCase.last_working_day.desc(), ExitCase.id.desc()).options(lazyload(ExitCase.events), lazyload(ExitCase.letters))
    ids = visible_employee_ids(db, user)
    if ids is not None:
        stmt = stmt.where(ExitCase.employee_id.in_(ids or {-1}))
    if status:
        stmt = stmt.where(ExitCase.status == status)
    if search:
        stmt = stmt.where(ExitCase.employee_id.in_(select(Employee.id).where(name_search(search))))
    rows, meta = paged(db, stmt, page, page_size)
    return {"items": [case_row(c) | {"is_own": is_own(user, c)} for c in rows], **meta}


@router.get("/preview", summary="My notice period and last working day if I resign today")
def preview(db: DB, user: User = CanView):
    if user.employee_id is None:
        raise AppError("Your login isn't linked to an employee record.", code="no_employee")
    days = svc.notice_days(db.get(Employee, user.employee_id), date.today(), svc.policy(db))
    return {"notice_days": days, "resignation_date": date.today(), "last_working_day": svc.last_working_day(date.today(), days)}


class ResignIn(BaseModel):
    reason: LongText = ""
    requested_last_day: date | None = None


@router.post("/resign", status_code=201)
def resign(body: ResignIn, db: DB, user: User = CanView):  # every employee, managers included
    case = svc.resign(db, user, body.model_dump())
    db.commit()
    return case_out(db, case, user)


class RecordIn(BaseModel):
    employee_id: int
    kind: str = Field(pattern="^(termination|retirement|contract_end|death)$")
    resignation_date: date
    last_working_day: date
    reason: LongText = ""


@router.post("/cases", status_code=201, summary="HR records a termination, retirement, end of contract or death")
def record(body: RecordIn, db: DB, user: User = CanUpdateCompliance):
    _need_hr(db, user)
    emp = db.get(Employee, body.employee_id)
    if emp is None:
        raise NotFoundError("Employee not found")
    case = svc.record_exit(db, user, emp, body.model_dump(exclude={"employee_id"}))
    db.commit()
    return case_out(db, case, user)


@router.get("/cases/{exit_id}")
def case_detail(exit_id: int, db: DB, user: User = CanView):
    return case_out(db, get_case(db, user, exit_id), user)


@router.post("/cases/{exit_id}/withdraw")
def withdraw(exit_id: int, db: DB, user: User = CanView):
    case = get_case(db, user, exit_id)
    if not ((is_own(user, case) and case.status == ExitStatus.PENDING) or (is_hr(db, user) and not is_own(user, case) and case.status != ExitStatus.PENDING)):
        raise PermissionDeniedError("The employee can withdraw a pending resignation; HR can cancel an accepted exit.")
    svc.withdraw(db, case, user)
    db.commit()
    return case_out(db, case, user)


class LastDayIn(BaseModel):
    last_working_day: date
    notice_waived: bool = False
    gratuity_min_waived: bool = False
    note: LongText = ""


@router.patch("/cases/{exit_id}/last-day", summary="Change the last working day; optionally waive the notice shortfall")
def last_day(exit_id: int, body: LastDayIn, db: DB, user: User = CanUpdateCompliance):
    case = get_case(db, user, exit_id)
    _need_hr(db, user, case)
    svc.change_last_day(db, case, body.last_working_day, body.notice_waived, body.note, user)
    case.gratuity_min_waived = body.gratuity_min_waived
    db.commit()
    return case_out(db, case, user)


# =========================================================================================
# Clearance
# =========================================================================================
class ClearanceItem(BaseModel):
    text: SafeStr
    done: bool = False


class ClearanceIn(BaseModel):
    items: list[ClearanceItem] | None = Field(None, min_length=1, max_length=30)
    remarks: LongText | None = None
    recovery_amount: float | None = Field(None, ge=0, le=10_000_000)
    cleared: bool | None = None
    assignee_id: int | None = None


@router.get("/clearances/mine", summary="Open clearances I can complete, earliest last working day first")
def my_clearances(db: DB, user: User = CanView, search: SafeStr | None = Query(None, max_length=80), page: PageNo = 1, page_size: PageSize = 20):
    stmt = (select(ExitClearance).join(ExitClearance.exit).where(ExitCase.status == ExitStatus.NOTICE, ExitClearance.status != "cleared",
                                                                 or_(ExitClearance.assignee_id.is_(None), ExitClearance.assignee_id == user.id)))
    if user.employee_id is not None:
        stmt = stmt.where(ExitCase.employee_id != user.employee_id)
    if not is_hr(db, user):  # the same rules as can_clear
        mine = [ExitClearance.assignee_id == user.id]
        if user.role == Role.MANAGER and has_permission(db, user.role, M, Action.APPROVE):
            mine.append(and_(ExitClearance.department == "manager", ExitCase.employee_id.in_(visible_employee_ids(db, user) or {-1})))
        stmt = stmt.where(or_(*mine))
    if search:
        stmt = stmt.where(ExitCase.employee_id.in_(select(Employee.id).where(name_search(search))))
    light = contains_eager(ExitClearance.exit).options(*(lazyload(a) for a in (ExitCase.events, ExitCase.clearances, ExitCase.kt_items, ExitCase.interview,
                                                                               ExitCase.settlement, ExitCase.letters)))
    rows, meta = paged(db, stmt.options(light).order_by(ExitCase.last_working_day, ExitClearance.id), page, page_size)
    return {"items": [clearance_out(db, c, user, with_employee=True) for c in rows], **meta}


@router.get("/assignees", summary="Find an active user a clearance can be assigned to")
def assignees(db: DB, _: User = CanUpdateCompliance, search: SafeStr | None = Query(None, max_length=80)):
    roles = [r.value for r in Role if has_permission(db, r, M, Action.VIEW)]
    return choices.users(db, roles, search)


@router.patch("/clearances/{clearance_id}")
def update_clearance(clearance_id: int, body: ClearanceIn, db: DB, user: User = CanView):
    c = db.get(ExitClearance, clearance_id)
    if c is None or not can_clear(db, user, c):
        raise NotFoundError("Clearance not found")
    if "assignee_id" in body.model_fields_set and body.assignee_id != c.assignee_id:
        _need_hr(db, user, c.exit)
        target = db.get(User, body.assignee_id) if body.assignee_id else None
        if body.assignee_id and (target is None or not target.is_active or target.employee_id == c.exit.employee_id):
            raise AppError("Choose another active user.", code="bad_assignee")
        c.assignee = target
        if target and target.id != user.id:
            svc.notifications.notify(db, [target.id], f"Exit clearance: {c.exit.employee.full_name}",
                                     f"You were assigned the {c.department.upper() if c.department == 'it' else c.department} clearance.",
                                     link="/compliance-exit/exits?tab=clearances")
    svc.update_clearance(db, c, user, items=[i.model_dump() for i in body.items] if body.items is not None else None, remarks=body.remarks,
                         recovery=body.recovery_amount, cleared=body.cleared)
    db.commit()
    db.refresh(c)
    return clearance_out(db, c, user, with_employee=True)


# =========================================================================================
# Knowledge transfer (7.8)
# =========================================================================================
class KTIn(BaseModel):
    title: SafeStr
    description: LongText = ""
    recipient_id: int | None = None
    due_date: date | None = None
    status: str = Field("pending", pattern="^(pending|in_progress|done)$")


def _kt(db, user: User, item_id: int, *, recipient_ok: bool = False) -> tuple[KTItem, ExitCase]:
    item = db.get(KTItem, item_id)
    case = db.get(ExitCase, item.exit_id) if item else None
    if item is None or not (can_kt(db, user, case) or (recipient_ok and user.employee_id is not None and item.recipient_id == user.employee_id)):
        raise NotFoundError("Item not found")
    return item, case


def _kt_open(case: ExitCase) -> None:
    if case.status not in (ExitStatus.PENDING, ExitStatus.NOTICE):
        raise AppError("This exit is closed.", code="bad_status")


def _check_recipient(db, case: ExitCase, rid: int | None) -> None:
    if rid is None:
        return
    emp = db.get(Employee, rid)
    if emp is None or emp.status == EmployeeStatus.EXITED or rid == case.employee_id:
        raise AppError("Choose another active employee to receive the handover.", code="bad_recipient")


@router.get("/kt/mine", summary="Handover items assigned to me")
def kt_mine(db: DB, user: User = CanView):
    rows = db.execute(select(KTItem, ExitCase).join(ExitCase, ExitCase.id == KTItem.exit_id).where(
        KTItem.recipient_id == (user.employee_id or -1), ExitCase.status.in_((ExitStatus.NOTICE, ExitStatus.COMPLETED)))).unique()
    return [kt_out(i) | {"from": c.employee.full_name, "last_working_day": c.last_working_day} for i, c in rows]


@router.get("/kt/people", summary="Find a colleague who can receive a handover")
def kt_people(db: DB, _: User = CanView, search: SafeStr | None = Query(None, max_length=80)):
    return choices.employees(db, search)


@router.post("/cases/{exit_id}/kt", status_code=201)
def add_kt(exit_id: int, body: KTIn, db: DB, user: User = CanView):
    case = get_case(db, user, exit_id)
    if not can_kt(db, user, case):
        raise PermissionDeniedError("You can't edit this handover.")
    _kt_open(case)
    _check_recipient(db, case, body.recipient_id)
    case.kt_items.append(KTItem(**body.model_dump()))
    db.commit()
    return case_out(db, case, user)


@router.put("/kt/{item_id}")
def edit_kt(item_id: int, body: KTIn, db: DB, user: User = CanView):
    item, case = _kt(db, user, item_id)
    _kt_open(case)
    _check_recipient(db, case, body.recipient_id)
    was_done = all(i.status == "done" for i in case.kt_items)
    for k, v in body.model_dump().items():
        setattr(item, k, v)
    if not was_done and all(i.status == "done" for i in case.kt_items):
        svc.log(case, "Knowledge transfer completed", tone="success", icon="book-open-check", actor=user)
    db.commit()
    db.refresh(item)
    return kt_out(item)


@router.delete("/kt/{item_id}", response_model=Message)
def delete_kt(item_id: int, db: DB, user: User = CanView):
    item, case = _kt(db, user, item_id)
    _kt_open(case)
    for d in item.documents:
        documents.delete_file(d)
    db.delete(item)
    db.commit()
    return Message(detail="Item deleted")


@router.post("/kt/{item_id}/documents", status_code=201, max_body_size=UPLOAD_BODY)
def upload_kt(item_id: int, db: DB, file: UploadFile = File(...), user: User = CanView):
    item, case = _kt(db, user, item_id)
    _kt_open(case)
    f = documents.store_stream(file.file, file.filename or "file")
    item.documents.append(KTDocument(original_filename=f.original_filename, stored_filename=f.stored_filename, content_type=f.content_type,
                                     size_bytes=f.size_bytes, uploaded_by_id=user.id))
    db.commit()
    return kt_out(item)


@router.get("/kt/documents/{doc_id}/download", response_class=FileResponse)
def download_kt(doc_id: int, db: DB, user: User = CanView):
    d = db.get(KTDocument, doc_id)
    if d is None:
        raise NotFoundError("Document not found")
    _kt(db, user, d.item_id, recipient_ok=True)
    audit.log_event(db, "download", "ex_kt_documents", d.id)
    db.commit()
    return FileResponse(documents.open_path(d), media_type=d.content_type, filename=d.original_filename, headers=NO_STORE)


# =========================================================================================
# Exit interview (7.11) - answers for HR and Admin only
# =========================================================================================
class InterviewIn(BaseModel):
    primary_reason: str = Field(max_length=30)
    reasons: list[str] = Field(default_factory=list, max_length=12)
    ratings: dict[str, int] = Field(default_factory=dict)
    would_recommend: bool | None = None
    would_rejoin: bool | None = None
    liked: LongText = ""
    improve: LongText = ""
    comments: LongText = ""


def interview_out(i: ExitInterview) -> dict:
    return {k: getattr(i, k) for k in (*InterviewIn.model_fields, "conducted_on", "tenure_months")}


def _interview_reader(user: User) -> None:
    if not is_interview_reader(user):
        raise PermissionDeniedError("Exit interview answers are visible to HR and Admin only.")


@router.get("/cases/{exit_id}/interview")
def get_interview(exit_id: int, db: DB, user: User = CanView):
    case = get_case(db, user, exit_id)
    _interview_reader(user)
    return interview_out(case.interview) if case.interview else None


@router.put("/cases/{exit_id}/interview")
def save_interview(exit_id: int, body: InterviewIn, db: DB, user: User = CanView):
    case = get_case(db, user, exit_id)
    own, hr = is_own(user, case), is_hr(db, user)
    if not (own or hr):
        raise PermissionDeniedError("Only the employee or HR can fill in the exit interview.")
    if case.status not in (ExitStatus.NOTICE, ExitStatus.COMPLETED):
        raise AppError("The exit interview opens once the exit is accepted.", code="bad_status")
    if case.interview and (own or not hr):
        raise AppError("The exit interview has already been submitted.", code="already_submitted")
    if body.primary_reason not in svc.REASONS or set(body.reasons) - set(svc.REASONS):
        raise AppError("Choose a reason from the list.", code="bad_reason")
    if set(body.ratings) - set(svc.RATING_TOPICS) or any(not 1 <= v <= 5 for v in body.ratings.values()):
        raise AppError("Ratings must be 1 to 5.", code="bad_rating")
    e = case.employee
    y, m, _ = svc.service_length(e.joining_date, case.last_working_day)
    i = case.interview
    if i is None:
        i = ExitInterview(conducted_on=date.today(), submitted_by_id=user.id)
        case.interview = i
        svc.log(case, "Exit interview completed", icon="message-square", tone="success", actor=user)
    for k, v in body.model_dump().items():
        setattr(i, k, v)
    i.exit_kind, i.tenure_months = case.kind, y * 12 + m
    i.department_id, i.designation_id, i.site_id, i.manager_id = e.department_id, e.designation_id, e.site_id, e.manager_id
    db.commit()
    return interview_out(i) if is_interview_reader(user) else {"detail": "Thank you. Your answers are visible to HR only."}


@router.get("/interviews/summary", summary="Reasons for leaving (HR and Admin)")
def interview_summary(db: DB, user: User = CanView):
    _interview_reader(user)
    rows = db.scalars(select(ExitInterview)).all()
    n = len(rows)

    def percent(field: str):
        vals = [getattr(r, field) for r in rows if getattr(r, field) is not None]
        return round(100 * sum(vals) / len(vals)) if vals else None

    ratings = {}
    for t, label in svc.RATING_TOPICS.items():
        vals = [r.ratings[t] for r in rows if t in (r.ratings or {})]
        ratings[label] = round(sum(vals) / len(vals), 2) if vals else None
    counts = sorted(((label, sum(1 for r in rows if r.primary_reason == k)) for k, label in svc.REASONS.items()), key=lambda x: -x[1])
    return {"count": n, "reasons": [{"label": label, "count": c} for label, c in counts if c], "ratings": ratings,
            "would_recommend": percent("would_recommend"), "would_rejoin": percent("would_rejoin"),
            "avg_tenure_months": round(sum(r.tenure_months for r in rows) / n, 1) if n else None}


# =========================================================================================
# Full and final settlement (7.9)
# =========================================================================================
@router.post("/cases/{exit_id}/settlement", summary="Calculate (or recalculate) the settlement")
def compute(exit_id: int, db: DB, user: User = CanUpdateCompliance):
    case = get_case(db, user, exit_id)
    _need_hr(db, user, case)
    svc.compute_settlement(db, case, user)
    db.commit()
    return case_out(db, case, user)


class ManualLine(BaseModel):
    kind: str = Field(pattern="^(earning|deduction)$")
    label: SafeStr
    amount: float = Field(gt=0, le=100_000_000)


class ManualIn(BaseModel):
    lines: list[ManualLine] = Field(max_length=20)


@router.put("/cases/{exit_id}/settlement/manual", summary="Bonus, TDS, loan recovery and other HR lines")
def manual_lines(exit_id: int, body: ManualIn, db: DB, user: User = CanUpdateCompliance):
    case = get_case(db, user, exit_id)
    _need_hr(db, user, case)
    if case.settlement is None or case.settlement.status != FnfStatus.DRAFT:
        raise AppError("Only a draft settlement can be changed.", code="bad_status")
    case.settlement.manual = [x.model_dump() for x in body.lines]
    svc.compute_settlement(db, case)
    db.commit()
    return case_out(db, case, user)


@router.post("/cases/{exit_id}/settlement/submit")
def submit_settlement(exit_id: int, db: DB, user: User = CanUpdateCompliance):
    case = get_case(db, user, exit_id)
    _need_hr(db, user, case)
    svc.submit_settlement(db, case, user)
    db.commit()
    return case_out(db, case, user)


class PaidIn(BaseModel):
    paid_on: date
    payment_reference: str = Field(min_length=3, max_length=80, pattern=r"^[A-Za-z0-9/\- ]+$")


@router.post("/cases/{exit_id}/settlement/paid")
def mark_paid(exit_id: int, body: PaidIn, db: DB, user: User = CanUpdateCompliance):
    case = get_case(db, user, exit_id)
    _need_hr(db, user, case)
    s = case.settlement
    if s is None or s.status != FnfStatus.APPROVED:
        raise AppError("Only an approved settlement can be marked paid.", code="bad_status")
    if s.paid_on:
        raise AppError("This settlement is already marked paid.", code="bad_status")
    if body.paid_on > date.today():
        raise AppError("The payment date can't be in the future.", code="bad_date")
    s.paid_on, s.payment_reference = body.paid_on, body.payment_reference
    svc.log(case, "Settlement paid", f"Reference {body.payment_reference}", tone="success", icon="banknote", actor=user)
    db.commit()
    return case_out(db, case, user)


# =========================================================================================
# Letters (7.10)
# =========================================================================================
class LetterIn(BaseModel):
    body: str = Field(min_length=20, max_length=8000)


def _kind(kind: str) -> str:
    if kind not in svc.LETTER_TITLES:
        raise NotFoundError("Letter not found")
    return kind


@router.get("/letter-templates")
def letter_templates(db: DB, _: User = CanUpdateCompliance):
    out = [{"kind": k, "title": t, "body": svc.letter_template(db, k).body} for k, t in svc.LETTER_TITLES.items()]
    db.commit()
    return {"templates": out, "placeholders": svc.PLACEHOLDERS}


@router.put("/letter-templates/{kind}")
def save_template(kind: str, body: LetterIn, db: DB, user: User = CanUpdateCompliance):
    t = svc.letter_template(db, _kind(kind))
    t.body, t.updated_by_id = body.body, user.id
    db.commit()
    return {"kind": kind, "body": t.body}


@router.get("/cases/{exit_id}/letters/{kind}/draft", summary="Template filled in for this employee, ready to edit")
def letter_draft(exit_id: int, kind: str, db: DB, user: User = CanUpdateCompliance):
    case = get_case(db, user, exit_id)
    _need_hr(db, user, case)
    text = svc.fill(svc.letter_template(db, _kind(kind)).body, svc.letter_context(case, user.full_name))
    db.commit()
    return {"kind": kind, "body": text}


@router.post("/cases/{exit_id}/letters/{kind}", status_code=201)
def generate_letter(exit_id: int, kind: str, body: LetterIn, db: DB, user: User = CanUpdateCompliance):
    case = get_case(db, user, exit_id)
    _need_hr(db, user, case)
    svc.generate_letter(db, case, _kind(kind), body.body, user)
    db.commit()
    db.refresh(case)
    return case_out(db, case, user)


@router.get("/cases/{exit_id}/letters/{kind}/download", response_class=FileResponse)
def download_letter(exit_id: int, kind: str, db: DB, user: User = CanView):
    case = get_case(db, user, exit_id)
    letter = next((x for x in case.letters if x.kind == _kind(kind)), None)
    doc = db.get(EmployeeDocument, letter.document_id) if letter and letter.document_id else None
    if doc is None or not (is_hr(db, user) or is_own(user, case)):
        raise NotFoundError("Letter not found")
    audit.log_event(db, "download", "employee_documents", doc.id)
    db.commit()
    return FileResponse(documents.open_path(doc), media_type=doc.content_type, filename=doc.original_filename, headers=NO_STORE)


# =========================================================================================
# Contractor documents (7.5)
# =========================================================================================
class ContractorIn(BaseModel):
    name: SafeStr = Field(max_length=150)
    service: str = Field("", max_length=150)
    contact_name: str = Field("", max_length=120)
    contact_email: str = Field("", max_length=255, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$")
    contact_phone: str = Field("", max_length=20, pattern=r"^[0-9+() \-]*$")
    is_active: bool = True


DOC_TYPES = {"labour_licence": "Labour licence", "pf_registration": "PF registration", "esic_registration": "ESIC registration", "agreement": "Agreement",
             "insurance": "Insurance policy", "gst": "GST certificate", "police_verification": "Police verification", "other": "Other"}


def doc_out(d: ContractorDocument) -> dict:
    days = (d.expiry_date - date.today()).days if d.expiry_date else None
    state = "none" if days is None else "expired" if days < 0 else "expiring" if days <= svc.EXPIRY_WARNING_DAYS else "valid"
    return {"id": d.id, "doc_type": d.doc_type, "doc_label": DOC_TYPES.get(d.doc_type, d.doc_type), "reference": d.reference, "issue_date": d.issue_date,
            "expiry_date": d.expiry_date, "days_left": days, "state": state, "filename": d.original_filename,
            "notified": d.expiry_date is not None and d.notified_for == d.expiry_date}


def contractor_out(c: Contractor) -> dict:
    docs = [doc_out(d) for d in c.documents]
    return {k: getattr(c, k) for k in ("id", *ContractorIn.model_fields)} | {
        "documents": docs, "expiring": sum(d["state"] == "expiring" for d in docs), "expired": sum(d["state"] == "expired" for d in docs)}


def _contractor(db, cid: int) -> Contractor:
    c = db.get(Contractor, cid)
    if c is None:
        raise NotFoundError("Contractor not found")
    return c


def _unique_name(db, name: str, cid: int | None = None) -> None:
    if db.scalar(select(Contractor.id).where(func.lower(Contractor.name) == name.lower(), Contractor.id != (cid or -1))):
        raise AppError("A contractor with this name already exists.", code="duplicate")


@router.get("/contractors")
def contractors(db: DB, _: User = CanExportCompliance):
    return {"doc_types": DOC_TYPES, "items": [contractor_out(c) for c in db.scalars(select(Contractor).order_by(Contractor.name)).unique()]}


@router.post("/contractors", status_code=201)
def add_contractor(body: ContractorIn, db: DB, _: User = CanUpdateCompliance):
    _unique_name(db, body.name)
    c = Contractor(**body.model_dump())
    db.add(c)
    db.commit()
    return contractor_out(c)


@router.post("/contractors/check-expiry", summary="Send expiry alerts now (also runs daily)")
def check_expiry(db: DB, _: User = CanUpdateCompliance):
    sent = svc.check_contractor_expiry(db)
    db.commit()
    return {"sent": sent}


@router.put("/contractors/{cid}")
def edit_contractor(cid: int, body: ContractorIn, db: DB, _: User = CanUpdateCompliance):
    c = _contractor(db, cid)
    _unique_name(db, body.name, cid)
    for k, v in body.model_dump().items():
        setattr(c, k, v)
    db.commit()
    return contractor_out(c)


@router.post("/contractors/{cid}/documents", status_code=201, max_body_size=UPLOAD_BODY)
def add_contractor_doc(cid: int, db: DB, user: User = CanUpdateCompliance, file: UploadFile = File(...), doc_type: str = Form(...),
                       reference: str = Form("", max_length=80), issue_date: date | None = Form(None), expiry_date: date | None = Form(None)):
    c = _contractor(db, cid)
    if doc_type not in DOC_TYPES:
        raise AppError("Choose a document type.", code="bad_type")
    if issue_date and expiry_date and expiry_date < issue_date:
        raise AppError("The expiry date can't be before the issue date.", code="bad_date")
    f = documents.store_stream(file.file, file.filename or "file")
    c.documents.append(ContractorDocument(doc_type=doc_type, reference=reference.strip(), issue_date=issue_date, expiry_date=expiry_date,
                                          original_filename=f.original_filename, stored_filename=f.stored_filename, content_type=f.content_type,
                                          size_bytes=f.size_bytes, uploaded_by_id=user.id))
    db.flush()
    svc.check_contractor_expiry(db)
    db.commit()
    db.refresh(c)
    return contractor_out(c)


def _cdoc(db, doc_id: int) -> ContractorDocument:
    d = db.get(ContractorDocument, doc_id)
    if d is None:
        raise NotFoundError("Document not found")
    return d


@router.get("/contractor-documents/{doc_id}/download", response_class=FileResponse)
def download_contractor_doc(doc_id: int, db: DB, _: User = CanExportCompliance):
    d = _cdoc(db, doc_id)
    if not d.stored_filename:
        raise NotFoundError("No file was uploaded")
    audit.log_event(db, "download", "ex_contractor_documents", d.id)
    db.commit()
    return FileResponse(documents.open_path(d), media_type=d.content_type, filename=d.original_filename, headers=NO_STORE)


@router.delete("/contractor-documents/{doc_id}", response_model=Message)
def delete_contractor_doc(doc_id: int, db: DB, _: User = CanDelete):
    d = _cdoc(db, doc_id)
    if d.stored_filename:
        documents.delete_file(d)
    db.delete(d)
    db.commit()
    return Message(detail="Document deleted")


# =========================================================================================
# Labour law updates (7.6)
# =========================================================================================
class LawIn(BaseModel):
    title: SafeStr
    category: str = Field(pattern="^(pf|esic|pt|gratuity|minimum_wages|bonus|leave|safety|other)$")
    jurisdiction: SafeStr = Field("Central", max_length=60)
    summary: LongText = ""
    old_rate: str = Field("", max_length=100)
    new_rate: str = Field("", max_length=100)
    effective_from: date
    reference_url: str = Field("", max_length=300, pattern=r"^$|^https?://\S+$")
    action: LongText = ""
    action_done: bool = False


def law_out(x: LabourLawUpdate) -> dict:
    return {k: getattr(x, k) for k in ("id", *LawIn.model_fields)} | {"in_effect": x.effective_from <= date.today()}


@router.get("/labour-laws")
def laws(db: DB, _: User = CanExportCompliance, category: str | None = Query(None, max_length=30)):
    stmt = select(LabourLawUpdate).order_by(LabourLawUpdate.effective_from.desc(), LabourLawUpdate.id.desc())
    return [law_out(x) for x in db.scalars(stmt.where(LabourLawUpdate.category == category) if category else stmt)]


@router.post("/labour-laws", status_code=201)
def add_law(body: LawIn, db: DB, user: User = CanUpdateCompliance):
    x = LabourLawUpdate(**body.model_dump(), created_by_id=user.id)
    db.add(x)
    db.commit()
    return law_out(x)


@router.put("/labour-laws/{law_id}")
def edit_law(law_id: int, body: LawIn, db: DB, _: User = CanUpdateCompliance):
    x = db.get(LabourLawUpdate, law_id)
    if x is None:
        raise NotFoundError("Update not found")
    for k, v in body.model_dump().items():
        setattr(x, k, v)
    db.commit()
    return law_out(x)


# =========================================================================================
# Settings -> Exit policy
# =========================================================================================
class GratuityIn(BaseModel):
    enabled: bool
    min_years: float = Field(ge=0, le=40)
    days_per_year: float = Field(ge=1, le=31)
    month_days: float = Field(ge=1, le=31)
    round_up_after_months: int = Field(ge=0, le=12)
    cap: float = Field(ge=0, le=100_000_000)
    wage_components: list[str] = Field(max_length=10)
    min_wage_percent: float = Field(0, ge=0, le=100)


class EncashmentIn(BaseModel):
    enabled: bool
    leave_codes: list[str] = Field(max_length=10)
    max_days: float = Field(ge=0, le=365)
    month_days: float = Field(ge=1, le=31)
    wage_components: list[str] = Field(max_length=10)
    recover_negative: bool


class PolicyIn(BaseModel):
    notice_days: int = Field(ge=0, le=365)
    probation_months: int = Field(ge=0, le=24)
    probation_notice_days: int = Field(ge=0, le=365)
    notice_by_designation: dict[str, int] = Field(default_factory=dict, max_length=500)
    notice_month_days: float = Field(ge=1, le=31)
    gratuity: GratuityIn
    encashment: EncashmentIn


def _policy_out(db) -> dict:
    return {"policy": svc.policy(db),
            "designations": [{"code": d.code, "name": d.name} for d in db.scalars(select(Designation).order_by(Designation.name)) if d.code],
            "leave_types": [{"code": t.code, "name": t.name} for t in db.scalars(select(LeaveType).where(LeaveType.paid.is_(True)).order_by(LeaveType.code))]}


@settings_router.get("/exit-policy")
def get_policy(db: DB, _: User = CanExportCompliance):
    return _policy_out(db)


@settings_router.put("/exit-policy")
def put_policy(body: PolicyIn, db: DB, user: User = CanUpdateCompliance):
    data = svc.validate_policy(body.model_dump())
    if set(data["notice_by_designation"]) - set(db.scalars(select(Designation.code))):
        raise AppError("Unknown designation code.", code="invalid_setting")
    app_settings.put(db, "exit_policy", data, user_id=user.id)
    db.commit()
    return _policy_out(db)
