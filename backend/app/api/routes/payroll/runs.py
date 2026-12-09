"""Payroll runs (3.5, 3.8) and payslips; compliance files, challans and statutory settings (7.1 - 7.4)."""
from __future__ import annotations

import calendar
from datetime import date

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import DB, require_roles
from app.api.routes.payroll.common import (
    CanExportCompliance, CanUpdate, CanUpdateCompliance, CanView, can, emp_mini, name_search,
)
from app.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module, Role
from app.models.employee import Employee
from app.models.payroll import Challan, Claim, ComplianceFile, PayrollRun, Payslip, RunStatus, StatutorySetting
from app.models.user import User
from app.schemas.common import LongText, Message
from app.services import audit, documents
from app.services.payroll import payroll as svc
from app.services.payroll import statutory

router = APIRouter(prefix="/payroll", tags=["Payroll"])
compliance_router = APIRouter(prefix="/compliance", tags=["Compliance"])


def payslip_counts(db, runs: list[PayrollRun]) -> dict[int, int]:
    return dict(db.execute(select(Payslip.run_id, func.count(Payslip.id)).where(Payslip.run_id.in_([r.id for r in runs] or [-1]))
                           .group_by(Payslip.run_id)).all())


def run_out(db, r: PayrollRun, *, detail: bool = False, count: int | None = None) -> dict:
    if count is None:
        count = payslip_counts(db, [r]).get(r.id, 0)
    out = {"id": r.id, "year": r.year, "month": r.month, "label": f"{calendar.month_name[r.month]} {r.year}", "status": r.status,
           "totals": r.totals or {}, "computed_at": r.computed_at, "reviewed_at": r.reviewed_at, "locked_at": r.locked_at,
           "payslips_emailed_at": r.payslips_emailed_at, "employees": count}
    if detail:
        out["warnings"] = (r.settings_used or {}).get("file_warnings", [])
        out["files"] = [file_out(f) for f in r.files]
        out["challans"] = [challan_out(c) for c in r.challans]
        out["rules"] = {k: v for k, v in (r.settings_used or {}).items() if k != "file_warnings"}
    return out


def slip_out(s: Payslip, *, run: PayrollRun | None = None) -> dict:
    run = run or s.run
    return {"id": s.id, "run_id": s.run_id, "period": f"{calendar.month_name[run.month]} {run.year}", "year": run.year, "month": run.month,
            "run_status": run.status, "employee": emp_mini(s.employee), "days_in_month": s.days_in_month, "paid_days": s.paid_days,
            "lop_days": s.lop_days, "earnings": s.earnings, "deductions": s.deductions, "employer": s.employer, "statutory": s.statutory,
            "gross": s.gross, "net_pay": s.net_pay, "notes": s.notes or [], "has_pdf": bool(s.stored_filename), "emailed_at": s.emailed_at}


def file_out(f: ComplianceFile) -> dict:
    return {"id": f.id, "run_id": f.run_id, "kind": f.kind, "name": f.original_filename, "size_bytes": f.size_bytes, "created_at": f.created_at}


def challan_out(c: Challan) -> dict:
    return {"id": c.id, "run_id": c.run_id, "kind": c.kind, "amount": c.amount, "due_date": c.due_date, "challan_number": c.challan_number,
            "paid_on": c.paid_on, "overdue": c.paid_on is None and c.due_date < date.today()}


def _run(db, run_id: int) -> PayrollRun:
    r = db.get(PayrollRun, run_id)
    if r is None:
        raise NotFoundError("Payroll run not found")
    return r


# ---- Runs (HR) -----------------------------------------------------------------------------
class RunIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)


@router.get("/runs")
def list_runs(db: DB, _: User = CanUpdate):
    runs = db.scalars(select(PayrollRun).order_by(PayrollRun.year.desc(), PayrollRun.month.desc()).limit(120)).all()
    counts = payslip_counts(db, runs)
    return [run_out(db, r, count=counts.get(r.id, 0)) for r in runs]


@router.post("/runs", status_code=201, summary="Start a payroll run for a month and compute it")
def create_run(body: RunIn, db: DB, user: User = CanUpdate):
    if db.scalar(select(PayrollRun.id).where(PayrollRun.year == body.year, PayrollRun.month == body.month)):
        raise ConflictError("A payroll run for this month already exists.")
    if date(body.year, body.month, 1) > date.today():
        raise AppError("You can't run payroll for a future month.", code="future_month")
    r = PayrollRun(year=body.year, month=body.month, status=RunStatus.DRAFT, created_by_id=user.id)
    db.add(r)
    db.flush()
    svc.compute(db, r)
    db.commit()
    return run_out(db, r, detail=True)


@router.get("/runs/{run_id}")
def get_run(run_id: int, db: DB, _: User = CanUpdate):
    return run_out(db, _run(db, run_id), detail=True)


@router.get("/runs/{run_id}/payslips")
def run_payslips(run_id: int, db: DB, _: User = CanUpdate, search: str | None = Query(None, max_length=80),
                 page: int = Query(1, ge=1, le=100_000), page_size: int = Query(25, ge=1, le=100)):
    r = _run(db, run_id)
    stmt = select(Payslip).join(Employee, Payslip.employee_id == Employee.id).where(Payslip.run_id == r.id)
    if search:
        stmt = stmt.where(name_search(search))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Employee.employee_code).offset((page - 1) * page_size).limit(page_size)).unique()
    items = [slip_out(s, run=r) for s in rows]
    audit.log_event(db, "view_sensitive", "pay_runs", r.id, {"payslips": len(items), "page": page})
    db.commit()
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("/runs/{run_id}/compute", summary="Recompute a draft run (attendance, leave, overtime and claims may have changed)")
def recompute(run_id: int, db: DB, _: User = CanUpdate):
    r = _run(db, run_id)
    svc.compute(db, r)
    db.commit()
    return run_out(db, r, detail=True)


@router.post("/runs/{run_id}/review", summary="Draft -> Reviewed")
def review(run_id: int, db: DB, user: User = CanUpdate):
    r = _run(db, run_id)
    svc.review(db, r, user)
    db.commit()
    return run_out(db, r, detail=True)


@router.post("/runs/{run_id}/reopen", summary="Reviewed -> Draft (to correct and recompute)")
def reopen(run_id: int, db: DB, _: User = CanUpdate):
    r = _run(db, run_id)
    svc.reopen(db, r)
    db.commit()
    return run_out(db, r, detail=True)


@router.post("/runs/{run_id}/lock", summary="Reviewed -> Locked: payslip PDFs, statutory files and challans")
def lock(run_id: int, db: DB, user: User = CanUpdate):
    r = _run(db, run_id)
    svc.lock(db, r, user)
    db.commit()
    return run_out(db, r, detail=True)


class UnlockIn(BaseModel):
    reason: LongText = Field(min_length=5)


@router.post("/runs/{run_id}/unlock", summary="Admin only: Locked -> Reviewed, with a reason in the audit log")
def unlock(run_id: int, body: UnlockIn, db: DB, user: User = Depends(require_roles(Role.ADMIN))):
    r = _run(db, run_id)
    svc.unlock(db, r, user, body.reason)
    db.commit()
    return run_out(db, r, detail=True)


@router.post("/runs/{run_id}/email", summary="Email payslips (PDF attached) to employees")
def email(run_id: int, db: DB, _: User = CanUpdate):
    r = _run(db, run_id)
    n = svc.email_payslips(db, r)
    db.commit()
    return Message(detail=f"Payslips emailed to {n} employee(s)")


@router.delete("/runs/{run_id}", response_model=Message)
def delete_run(run_id: int, db: DB, _: User = CanUpdate):
    r = _run(db, run_id)
    if r.status != RunStatus.DRAFT:
        raise AppError("Only draft runs can be deleted.", code="bad_status")
    for c in db.scalars(select(Claim).where(Claim.payroll_run_id == r.id)):
        c.payroll_run_id = None
    db.delete(r)
    db.commit()
    return Message(detail="Payroll run deleted")


# ---- Payslips (everyone: own; HR: all) -----------------------------------------------------------
@router.get("/payslips", summary="Payslips: your own (locked months), or everyone's for HR")
def payslips(db: DB, user: User = CanView, employee_id: int | None = None, year: int | None = Query(None, ge=2000, le=2100)):
    hr = can(db, user, Action.UPDATE)
    target = employee_id if hr and employee_id else (user.employee_id or -1)  # others' payslips: HR only
    stmt = select(Payslip).join(PayrollRun).where(Payslip.employee_id == target)
    if not hr:
        stmt = stmt.where(PayrollRun.status == RunStatus.LOCKED)
    if year:
        stmt = stmt.where(PayrollRun.year == year)
    if hr and target != user.employee_id:
        audit.log_event(db, "view_sensitive", "pay_payslips", None, {"employee_id": target})
        db.commit()
    return [slip_out(s) for s in db.scalars(stmt.order_by(PayrollRun.year.desc(), PayrollRun.month.desc())).unique()]


def _slip(db, user: User, slip_id: int) -> Payslip:
    s = db.get(Payslip, slip_id)
    hr = can(db, user, Action.UPDATE)
    if s is None or (not hr and (s.employee_id != user.employee_id or s.run.status != RunStatus.LOCKED)):
        raise NotFoundError("Payslip not found")
    return s


@router.get("/payslips/{slip_id}")
def payslip(slip_id: int, db: DB, user: User = CanView):
    s = _slip(db, user, slip_id)
    if s.employee_id != user.employee_id:
        audit.log_event(db, "view_sensitive", "pay_payslips", s.id)
        db.commit()
    return slip_out(s)


@router.get("/payslips/{slip_id}/pdf", response_class=FileResponse)
def payslip_pdf(slip_id: int, db: DB, user: User = CanView):
    s = _slip(db, user, slip_id)
    if not s.stored_filename:
        raise AppError("The PDF is created when the payroll run is locked.", code="not_locked")
    audit.log_event(db, "download", "pay_payslips", s.id)
    db.commit()
    return FileResponse(documents.open_path(s), media_type="application/pdf",
                        filename=f"Payslip_{s.employee.employee_code}_{s.run.year}-{s.run.month:02d}.pdf", headers={"Cache-Control": "no-store"})


# ---- Compliance files & challans (7.4) --------------------------------------------------------
@compliance_router.get("/files", summary="Statutory files of locked payroll runs")
def files(db: DB, _: User = CanExportCompliance):
    runs = db.scalars(select(PayrollRun).where(PayrollRun.status == RunStatus.LOCKED).order_by(PayrollRun.year.desc(), PayrollRun.month.desc())).all()
    counts = payslip_counts(db, runs)
    return [{"run": run_out(db, r, count=counts.get(r.id, 0)), "files": [file_out(f) for f in r.files], "challans": [challan_out(c) for c in r.challans],
             "warnings": (r.settings_used or {}).get("file_warnings", [])} for r in runs if r.files or r.challans]  # imported history has no files


@compliance_router.get("/files/{file_id}/download", response_class=FileResponse)
def download_file(file_id: int, db: DB, _: User = CanExportCompliance):
    f = db.get(ComplianceFile, file_id)
    if f is None:
        raise NotFoundError("File not found")
    audit.log_event(db, "download", "pay_compliance_files", f.id, details={"kind": f.kind})
    db.commit()
    return FileResponse(documents.open_path(f), media_type=f.content_type, filename=f.original_filename, headers={"Cache-Control": "no-store"})


class ChallanIn(BaseModel):
    challan_number: str = Field(min_length=3, max_length=60, pattern=r"^[A-Za-z0-9/\-]+$")
    paid_on: date


@compliance_router.put("/challans/{challan_id}", summary="Record a challan payment")
def pay_challan(challan_id: int, body: ChallanIn, db: DB, _: User = CanUpdateCompliance):
    c = db.get(Challan, challan_id)
    if c is None:
        raise NotFoundError("Challan not found")
    if body.paid_on > date.today():
        raise AppError("The payment date is in the future.", code="bad_date")
    c.challan_number, c.paid_on = body.challan_number, body.paid_on
    db.commit()
    return challan_out(c)


# ---- Statutory settings ---------------------------------------------------------------------------
def setting_out(s: StatutorySetting, current_ids: set[int]) -> dict:
    return {"id": s.id, "kind": s.kind, "effective_from": s.effective_from, "config": s.config, "note": s.note,
            "current": s.id in current_ids, "updated_at": s.updated_at}


@compliance_router.get("/settings", summary="All statutory rule versions (current one flagged per kind)")
def settings_list(db: DB, user: User = CanView):
    if not (can(db, user, Action.EXPORT, Module.COMPLIANCE_EXIT) or can(db, user, Action.UPDATE)):
        raise PermissionDeniedError("You don't have access to statutory settings.")
    rows = db.scalars(select(StatutorySetting).order_by(StatutorySetting.kind, StatutorySetting.effective_from.desc())).all()
    today = date.today()
    current = {}
    for s in rows:
        if s.effective_from <= today and s.kind not in current:
            current[s.kind] = s.id
    return [setting_out(s, set(current.values())) for s in rows]


def _check_config(value, depth: int = 0) -> None:
    """Rule sets are small nested tables of numbers and short texts."""
    if depth > 6:
        raise AppError("These rules are nested too deeply.", code="invalid_setting")
    if isinstance(value, (dict, list)):
        if len(value) > 200:
            raise AppError("These rules have too many entries.", code="invalid_setting")
        for k in (value if isinstance(value, dict) else ()):
            _check_config(k, depth + 1)
        for v in (value.values() if isinstance(value, dict) else value):
            _check_config(v, depth + 1)
    elif isinstance(value, str) and len(value) > 300:
        raise AppError("A text in these rules is too long.", code="invalid_setting")
    elif isinstance(value, (int, float)) and abs(value) > 1e12:
        raise AppError("A number in these rules is too large.", code="invalid_setting")


class SettingIn(BaseModel):
    kind: str = Field(pattern="^(pf|esic|pt|payroll|claims)$")
    effective_from: date
    config: dict
    note: LongText = ""


@compliance_router.post("/settings", status_code=201, summary="Add a new version of a rule set from an effective date")
def settings_add(body: SettingIn, db: DB, user: User = CanUpdateCompliance):
    _check_config(body.config)
    statutory.validate(body.kind, body.config)
    locked = db.scalar(select(PayrollRun).where(PayrollRun.status == RunStatus.LOCKED).order_by(PayrollRun.year.desc(), PayrollRun.month.desc()))
    if locked and body.effective_from <= svc.month_bounds(locked.year, locked.month)[1]:
        raise AppError(f"Payroll up to {calendar.month_name[locked.month]} {locked.year} is locked. Choose an effective date after it.",
                       code="locked_period")
    existing = db.scalar(select(StatutorySetting).where(StatutorySetting.kind == body.kind, StatutorySetting.effective_from == body.effective_from))
    if existing:
        existing.config, existing.note, existing.updated_by_id = body.config, body.note, user.id
        s = existing
    else:
        s = StatutorySetting(kind=body.kind, effective_from=body.effective_from, config=body.config, note=body.note, updated_by_id=user.id)
        db.add(s)
    db.commit()
    return setting_out(s, set())

