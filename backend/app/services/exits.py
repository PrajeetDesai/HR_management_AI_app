"""
Exit management: resignations and last working day (7.7), clearance, full and final settlement (7.9),
relieving and experience letters (7.10) and contractor document expiry alerts (7.5).

Policy (notice, gratuity, leave encashment) lives in the app setting "exit_policy"
(Settings -> Exit policy), never hardcoded.

Salary and payroll: once an exit is accepted, payroll still computes the final month's payslip (so PF, ESIC
and PT filings stay complete) but holds it; the held pay is paid through the settlement. See `held_employees`.
"""
from __future__ import annotations

import calendar
import io
import logging
from datetime import date, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError
from app.core.permissions import Role
from app.db.base import utcnow
from app.models.employee import Employee, EmployeeStatus
from app.models.exits import (
    DEPARTMENTS, OPEN_STATUSES, Contractor, ContractorDocument, ExitCase, ExitClearance, ExitEvent, ExitLetter,
    ExitLetterTemplate, ExitStatus, FnfSettlement, FnfStatus,
)
from app.models.misc import EmployeeDocument
from app.models.payroll import Claim, LeaveType, PayrollRun, Payslip, RequestStatus, RunStatus
from app.models.user import User
from app.services import app_settings, documents, notifications
from app.services import approval_engine as approvals
from app.services.payroll import leave as leave_svc
from app.services.payroll import payroll as payroll_svc
from app.services.payroll import statutory
from app.services.recruitment.offers import _latin1, fmt_date
from app.services.recruitment.texts import fill

logger = logging.getLogger(__name__)
EXPIRY_WARNING_DAYS = 30
KINDS = {"resignation": "Resignation", "termination": "Termination", "retirement": "Retirement", "contract_end": "End of contract",
         "death": "Death in service"}
REASONS = {"better_pay": "Better pay", "career_growth": "Career growth", "manager": "Relationship with manager", "work_life": "Work-life balance",
           "workload": "Workload or stress", "relocation": "Relocation", "higher_studies": "Higher studies", "health": "Health", "family": "Family reasons",
           "culture": "Company culture", "job_content": "Nature of the job", "other": "Other"}
RATING_TOPICS = {"manager": "Manager", "pay": "Pay and benefits", "growth": "Growth opportunities", "culture": "Culture and team",
                 "workload": "Workload", "facilities": "Workplace and tools"}
CLEARANCE_ITEMS = {
    "it": ["Laptop and accessories returned", "Email and system access disabled", "Data backed up and handed over"],
    "finance": ["Advances and loans settled", "Pending claims checked", "Company cards returned"],
    "admin": ["ID and access cards returned", "Keys, SIM and other assets returned"],
    "manager": ["Knowledge transfer completed", "Work and files handed over"],
}


# =========================================================================================
# Policy
# =========================================================================================
def policy(db: Session) -> dict:
    p = app_settings.get(db, "exit_policy")
    defaults = app_settings.DEFAULTS["exit_policy"]
    return {**p, "gratuity": {**defaults["gratuity"], **p.get("gratuity", {})}, "encashment": {**defaults["encashment"], **p.get("encashment", {})}}


def _num(d: dict, key: str, lo: float, hi: float) -> None:
    v = d.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise AppError(f"{key} must be a number between {lo:g} and {hi:g}", code="invalid_setting")


def validate_policy(p: dict) -> dict:
    for k in ("notice_days", "probation_notice_days"):
        _num(p, k, 0, 365)
    _num(p, "probation_months", 0, 24)
    _num(p, "notice_month_days", 1, 31)
    for code, days in (p.get("notice_by_designation") or {}).items():
        _num({code: days}, code, 0, 365)
    g, e = p["gratuity"], p["encashment"]
    _num(g, "min_years", 0, 40)
    _num(g, "days_per_year", 1, 31)
    _num(g, "month_days", 1, 31)
    _num(g, "round_up_after_months", 0, 12)
    _num(g, "cap", 0, 100_000_000)
    _num(g, "min_wage_percent", 0, 100)
    _num(e, "max_days", 0, 365)
    _num(e, "month_days", 1, 31)
    for part in (g, e):
        if not part.get("wage_components") or set(part["wage_components"]) - set(payroll_svc.COMPONENTS):
            raise AppError("Choose at least one valid salary component.", code="invalid_setting")
    return p


# =========================================================================================
# Last working day (7.7)
# =========================================================================================
def add_months(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def notice_days(emp: Employee, on: date, pol: dict) -> int:
    """Probation notice, else the designation's notice, else the default."""
    if pol["probation_months"] and on < add_months(emp.joining_date, int(pol["probation_months"])):
        return int(pol["probation_notice_days"])
    code = emp.designation.code if emp.designation else None
    by = pol.get("notice_by_designation") or {}
    return int(by[code]) if code in by else int(pol["notice_days"])


def last_working_day(resigned_on: date, days: int) -> date:
    """Calendar days, counted from the day after the resignation. Zero notice = the same day."""
    return resigned_on + timedelta(days=days)


def notice_shortfall(case: ExitCase) -> int:
    return max(0, (case.policy_last_day - case.last_working_day).days)


# =========================================================================================
# Pure settlement calculations (7.9)
# =========================================================================================
def service_length(joined: date, last_day: date) -> tuple[int, int, int]:
    """(years, months, days) of continuous service; the last working day counts."""
    end = last_day + timedelta(days=1)
    if end <= joined:
        return 0, 0, 0
    months = (end.year - joined.year) * 12 + end.month - joined.month
    if add_months(joined, months) > end:
        months -= 1
    return months // 12, months % 12, (end - add_months(joined, months)).days


def wage(components: dict, names: list[str], min_percent: float = 0) -> float:
    total = sum(components.get(k, 0) for k in names)
    return max(total, sum(components.values()) * min_percent / 100)


def gratuity(components: dict, joined: date, last_day: date, cfg: dict, *, waive_minimum: bool = False) -> dict:
    """wages x days_per_year / month_days x years; a part-year above `round_up_after_months` counts as a full year."""
    y, m, d = service_length(joined, last_day)
    rounded = y + (1 if m > cfg["round_up_after_months"] or (m == cfg["round_up_after_months"] and d > 0) else 0)
    w = wage(components, cfg["wage_components"], cfg.get("min_wage_percent", 0))
    out = {"years": y, "months": m, "days": d, "service_years": rounded, "wages": round(w, 2), "amount": 0, "capped": False}
    if not cfg.get("enabled", True):
        return {**out, "eligible": False, "note": "Gratuity is turned off in the exit policy"}
    if y < cfg["min_years"] and not waive_minimum:
        return {**out, "eligible": False, "note": f"Service of {y} years {m} months is below the {cfg['min_years']:g}-year minimum"}
    raw = w * cfg["days_per_year"] / cfg["month_days"] * rounded
    amount = min(raw, cfg["cap"]) if cfg["cap"] else raw
    note = f"{w:,.2f} x {cfg['days_per_year']:g}/{cfg['month_days']:g} x {rounded} years"
    if amount < raw:
        note += f", capped at {cfg['cap']:,.0f}"
    return {**out, "eligible": True, "amount": statutory.rupees(amount), "capped": amount < raw, "note": note}


def leave_encashment(available: float, components: dict, cfg: dict) -> dict:
    """Positive balance is paid (up to max_days); a negative balance is recovered if the policy says so."""
    rate = wage(components, cfg["wage_components"]) / cfg["month_days"]
    if available < 0:
        days = -available if cfg.get("recover_negative") else 0
        return {"days": 0, "recover_days": days, "rate": round(rate, 2), "amount": 0, "recovery": statutory.rupees(days * rate)}
    days = min(available, cfg["max_days"]) if cfg.get("enabled", True) else 0
    return {"days": days, "recover_days": 0, "rate": round(rate, 2), "amount": statutory.rupees(days * rate), "recovery": 0}


def notice_recovery(days: int, components: dict, month_days: float) -> int:
    return statutory.rupees(sum(components.values()) / month_days * days) if days > 0 else 0


# =========================================================================================
# Timeline and cases
# =========================================================================================
def log(case: ExitCase, title: str, text: str = "", *, tone: str = "info", icon: str = "clock", actor: User | None = None, at=None) -> None:
    case.events.append(ExitEvent(title=title, text=text, tone=tone, icon=icon, actor=actor.full_name if actor else "", at=at or utcnow()))


def open_case(db: Session, employee_id: int) -> ExitCase | None:
    return db.scalar(select(ExitCase).where(ExitCase.employee_id == employee_id, ExitCase.status.in_(OPEN_STATUSES)))


def _employee_user(db: Session, employee_id: int | None) -> User | None:
    if employee_id is None:
        return None
    return db.scalar(select(User).where(User.employee_id == employee_id, User.is_active.is_(True)))


def _new_case(db: Session, emp: Employee, data: dict, user: User) -> ExitCase:
    if emp.status == EmployeeStatus.EXITED:
        raise AppError("This employee has already exited.", code="already_exited")
    if open_case(db, emp.id):
        raise AppError("There is already an open exit for this employee.", code="duplicate")
    start = data["resignation_date"]
    if start < emp.joining_date:
        raise AppError("The date can't be before the joining date.", code="bad_date")
    days = notice_days(emp, start, policy(db)) if data.get("kind", "resignation") == "resignation" else 0
    lwd = last_working_day(start, days)
    case = ExitCase(employee_id=emp.id, employee=emp, kind=data.get("kind", "resignation"), reason=data.get("reason") or "", resignation_date=start,
                    notice_days=days, policy_last_day=lwd, requested_last_day=data.get("requested_last_day"), last_working_day=lwd,
                    created_by_id=user.id)
    if case.requested_last_day and case.requested_last_day < start:
        raise AppError("The requested last working day can't be before the resignation date.", code="bad_date")
    db.add(case)
    return case


def resign(db: Session, user: User, data: dict) -> ExitCase:
    if user.employee_id is None:
        raise AppError("Your login isn't linked to an employee record.", code="no_employee")
    emp = db.get(Employee, user.employee_id)
    case = _new_case(db, emp, {**data, "kind": "resignation", "resignation_date": date.today()}, user)
    log(case, "Resignation submitted", f"Last working day by policy: {fmt_date(case.last_working_day)} ({case.notice_days} days' notice)",
        icon="file-pen-line", actor=user)
    db.flush()
    req = approvals.submit(db, "resignation", requester=user, entity_type="exit", entity_id=case.id, title=f"Resignation: {emp.full_name}",
                           payload={"employee": f"{emp.full_name} ({emp.employee_code})", "resignation_date": case.resignation_date.isoformat(),
                                    "notice_days": case.notice_days, "last_working_day": case.last_working_day.isoformat(),
                                    "requested_last_day": case.requested_last_day.isoformat() if case.requested_last_day else "-"})
    case.approval_request_id = req.id
    if req.status == "approved" and case.status == ExitStatus.PENDING:  # every step was skipped and the hook has not run
        accept(db, case)
    db.flush()
    return case


def record_exit(db: Session, user: User, emp: Employee, data: dict) -> ExitCase:
    """HR records a termination, retirement, end of contract or death (no approval chain)."""
    if user.employee_id == emp.id:
        raise AppError("Submit your own resignation instead.", code="self")
    case = _new_case(db, emp, data, user)
    case.last_working_day = case.policy_last_day = data.get("last_working_day") or case.resignation_date
    if case.last_working_day < case.resignation_date:
        raise AppError("The last working day can't be before the notice date.", code="bad_date")
    case.notice_days = (case.last_working_day - case.resignation_date).days
    case.gratuity_min_waived = case.kind == "death"
    log(case, f"{KINDS[case.kind]} recorded", f"Last working day: {fmt_date(case.last_working_day)}", icon="file-pen-line", actor=user)
    db.flush()
    accept(db, case)
    return case


def accept(db: Session, case: ExitCase) -> None:
    case.status = ExitStatus.NOTICE
    emp = case.employee
    emp.status, emp.exit_date = EmployeeStatus.NOTICE, case.last_working_day
    if not case.clearances:
        manager = _employee_user(db, emp.manager_id)
        for dept in DEPARTMENTS:
            case.clearances.append(ExitClearance(department=dept, items=[{"text": t, "done": False} for t in CLEARANCE_ITEMS[dept]], status="pending",
                                                 assignee_id=manager.id if dept == "manager" and manager else None))
        if manager:
            notifications.notify(db, [manager.id], f"Exit clearance: {emp.full_name}",
                                 f"Complete the manager clearance before {fmt_date(case.last_working_day)}.", link=f"/compliance-exit/exits/{case.id}")
    log(case, "Exit accepted", f"Serving notice until {fmt_date(case.last_working_day)}", tone="success", icon="circle-check")
    db.flush()


def _restore(case: ExitCase) -> None:
    case.employee.status, case.employee.exit_date = EmployeeStatus.ACTIVE, None


@approvals.on_decision("resignation", "exit")
def _resignation_decided(db: Session, request) -> None:
    case = db.get(ExitCase, int(request.entity_id))
    if case is None or case.status != ExitStatus.PENDING or (case.approval_request_id not in (None, request.id)):
        return
    if request.status == "approved":
        accept(db, case)
    elif request.status == "rejected":
        case.status = ExitStatus.REJECTED
        log(case, "Resignation not accepted", tone="danger", icon="circle-x")
    else:
        case.status = ExitStatus.WITHDRAWN
        log(case, "Resignation withdrawn", tone="warning", icon="undo-2")
    db.flush()


def withdraw(db: Session, case: ExitCase, user: User) -> None:
    """The employee withdraws while approval is pending; HR can also cancel an accepted exit (retention)."""
    if case.status == ExitStatus.PENDING:
        approvals.cancel(db, case.approval_request_id, user)
        return
    if case.status != ExitStatus.NOTICE:
        raise AppError(f"This exit is already {case.status}.", code="bad_status")
    if case.settlement and case.settlement.status != FnfStatus.DRAFT:
        raise AppError("The settlement is already in approval.", code="bad_status")
    case.status = ExitStatus.WITHDRAWN
    _restore(case)
    log(case, "Exit cancelled", "The employee stays with the company.", tone="warning", icon="undo-2", actor=user)
    db.flush()


def change_last_day(db: Session, case: ExitCase, new: date, waive: bool, note: str, user: User) -> None:
    if case.status != ExitStatus.NOTICE:
        raise AppError("The last working day can be changed only while serving notice.", code="bad_status")
    if case.settlement and case.settlement.status != FnfStatus.DRAFT:
        raise AppError("The settlement is already in approval.", code="bad_status")
    if new < case.resignation_date:
        raise AppError("The last working day can't be before the resignation date.", code="bad_date")
    case.last_working_day, case.notice_waived, case.employee.exit_date = new, waive, new
    short = notice_shortfall(case)
    log(case, f"Last working day set to {fmt_date(new)}", " ".join(x for x in (note, f"{short} days short of notice{' (waived)' if waive else ''}." if short else "") if x),
        icon="calendar-days", actor=user)
    db.flush()


# =========================================================================================
# Clearance
# =========================================================================================
def update_clearance(db: Session, c: ExitClearance, user: User, *, items=None, remarks=None, recovery=None, cleared: bool | None = None) -> None:
    case = c.exit
    if case.status != ExitStatus.NOTICE:
        raise AppError("Clearance is open only while the employee is serving notice.", code="bad_status")
    if case.settlement and case.settlement.status != FnfStatus.DRAFT:
        raise AppError("The settlement is already in approval.", code="bad_status")
    if items is not None:
        c.items = items
    if remarks is not None:
        c.remarks = remarks
    if recovery is not None:
        c.recovery_amount = recovery
    if cleared and not all(i["done"] for i in c.items):
        raise AppError("Tick every item before clearing the department.", code="items_open")
    was = c.status
    if cleared:
        c.status, c.cleared_by_id, c.cleared_at = "cleared", user.id, utcnow()
    elif cleared is False or was != "cleared":
        c.status, c.cleared_by_id, c.cleared_at = ("in_progress" if any(i["done"] for i in c.items) else "pending"), None, None
    elif not all(i["done"] for i in c.items):
        raise AppError("Reopen the department before unticking items.", code="cleared")
    label = "IT" if c.department == "it" else c.department.title()
    if c.status == "cleared" and was != "cleared":
        # The amount stays on the clearance and the settlement: managers see this timeline, but no amounts.
        log(case, f"{label} clearance done", "With a recovery" if c.recovery_amount else "", tone="success", icon="badge-check", actor=user)
        if all(x.status == "cleared" for x in case.clearances):
            notifications.notify_role(db, Role.HR.value, f"Clearance complete: {case.employee.full_name}", "The full and final settlement can be prepared.",
                                      link=f"/compliance-exit/exits/{case.id}")
    elif was == "cleared" and c.status != "cleared":
        log(case, f"{label} clearance reopened", tone="warning", icon="undo-2", actor=user)
    db.flush()


# =========================================================================================
# Payroll interplay
# =========================================================================================
def held_employees(db: Session, year: int, month: int) -> set[int]:
    """Employees whose pay for this month goes through full and final settlement (their last day is in or before it)."""
    _, end = payroll_svc.month_bounds(year, month)
    held = set()
    for case in db.scalars(select(ExitCase).where(ExitCase.status.in_((ExitStatus.NOTICE, ExitStatus.COMPLETED)))).unique():
        s = case.settlement
        if s is not None and s.status != FnfStatus.DRAFT:  # submitted: exactly the months it pays
            if any((m["year"], m["month"]) == (year, month) for m in s.calculation.get("months", [])):
                held.add(case.employee_id)
        elif case.last_working_day <= end:
            held.add(case.employee_id)
    return held


def pending_months(db: Session, case: ExitCase) -> list[tuple[int, int]]:
    """Months not yet paid: from the month after the last payslip paid in a locked run up to the last working day's month.
    With no paid payslip at all, only the final month (older months are assumed to be paid outside HRMS)."""
    emp, lwd = case.employee, case.last_working_day
    final = (lwd.year, lwd.month)
    paid = [(y, m) for a, y, m in db.execute(select(Payslip.amounts, PayrollRun.year, PayrollRun.month).join(PayrollRun, Payslip.run_id == PayrollRun.id)
                                             .where(Payslip.employee_id == emp.id, PayrollRun.status == RunStatus.LOCKED))
            if not ((a or {}).get("statutory") or {}).get("held_for_fnf")]
    if not paid:
        return [final]
    y, m = max(paid)
    out = []
    while (y, m) < final:
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        out.append((y, m))
    return out


def _salary_for(db: Session, case: ExitCase, year: int, month: int) -> dict:
    """The month's pay without reimbursements (claims are a separate settlement line)."""
    emp = case.employee
    start, end = payroll_svc.month_bounds(year, month)
    end = min(end, case.last_working_day)
    rules = payroll_svc.rules_for(db, year, month)
    inputs = payroll_svc.gather(db, {emp.id}, start, end)
    r = payroll_svc.employee_month(db, emp, year, month, rules, inputs["profiles"].get(emp.id), [], inputs["overtime"][emp.id],
                                   inputs["attendance"][emp.id], inputs["unpaid"][emp.id])
    return {"label": f"{calendar.month_abbr[month]} {year}", "year": year, "month": month, "paid_days": r["paid_days"], "days_in_month": r["days_in_month"],
            "lop_days": r["lop_days"], "earnings": r["earnings"], "gross": r["gross"], "deductions": r["deductions"], "notes": r["notes"]}


def leave_available(db: Session, emp: Employee, lt: LeaveType, on: date) -> float:
    b = leave_svc.balance(db, emp.id, lt, on.year, on)
    available = b["available"] or 0.0
    if on.year > date.today().year and not b["opening"]:
        # The new year's opening balance hasn't been carried forward yet.
        prev = leave_svc.balance(db, emp.id, lt, on.year - 1, date(on.year - 1, 12, 31))["available"] or 0.0
        available += min(max(prev, 0.0), lt.carry_forward_max)
    return round(available, 2)


def _line(code: str, label: str, amount: float, note: str = "") -> dict:
    return {"code": code, "label": label, "amount": amount, "note": note}


def compute_settlement(db: Session, case: ExitCase, user: User | None = None) -> FnfSettlement:
    if case.status != ExitStatus.NOTICE:
        raise AppError("The settlement is prepared while the exit is in notice.", code="bad_status")
    emp = case.employee
    if not emp.salary_structure:
        raise AppError("This employee has no salary structure.", code="no_salary")
    s = case.settlement
    if s is None:
        s = case.settlement = FnfSettlement(status=FnfStatus.DRAFT, manual=[])
    if s.status != FnfStatus.DRAFT:
        raise AppError("Only a draft settlement can be recalculated.", code="bad_status")
    pol, lwd = policy(db), case.last_working_day
    rules = payroll_svc.rules_for(db, lwd.year, lwd.month)
    comps, notes = payroll_svc.monthly_structure(emp, rules["payroll"]["fallback_split"])
    earnings, deductions = [], []

    months = [_salary_for(db, case, y, m) for y, m in pending_months(db, case)]
    for mo in months:
        earnings.append(_line("salary", f"Salary {mo['label']}", mo["gross"], f"{mo['paid_days']:g} of {mo['days_in_month']} days, including approved overtime"))
        for k, v in mo["deductions"].items():
            if v:
                deductions.append(_line(k, f"{payroll_svc.LABELS[k]} {mo['label']}", v))

    claims = [c for c in db.scalars(select(Claim).where(Claim.employee_id == emp.id, Claim.status == RequestStatus.APPROVED)).unique()
              if c.payroll_run_id is None or db.get(PayrollRun, c.payroll_run_id).status != RunStatus.LOCKED]
    if claims:
        earnings.append(_line("claims", "Approved claims", statutory.rupees(sum(c.amount_approved or 0 for c in claims)), f"{len(claims)} claim(s)"))

    leave_info = []
    for code in pol["encashment"]["leave_codes"]:
        lt = db.scalar(select(LeaveType).where(LeaveType.code == code, LeaveType.paid.is_(True)))
        if lt is None:
            continue
        available = leave_available(db, emp, lt, lwd)
        e = leave_encashment(available, comps, pol["encashment"])
        leave_info.append({"code": code, "available": available, **e})
        if e["amount"]:
            earnings.append(_line("leave", f"Leave encashment ({lt.name})", e["amount"], f"{e['days']:g} days x {e['rate']:,.2f}"))
        if e["recovery"]:
            deductions.append(_line("leave_recovery", f"Excess leave taken ({lt.name})", e["recovery"], f"{e['recover_days']:g} days x {e['rate']:,.2f}"))

    g = gratuity(comps, emp.joining_date, lwd, pol["gratuity"], waive_minimum=case.gratuity_min_waived)
    if g["amount"]:
        earnings.append(_line("gratuity", "Gratuity", g["amount"], g["note"]))

    short = notice_shortfall(case)
    notice = 0 if case.notice_waived or case.kind != "resignation" else notice_recovery(short, comps, pol["notice_month_days"])
    if notice:
        deductions.append(_line("notice", "Notice period shortfall", notice, f"{short} days x {sum(comps.values()) / pol['notice_month_days']:,.2f}"))
    for c in case.clearances:
        if c.recovery_amount:
            deductions.append(_line("recovery", f"{'IT' if c.department == 'it' else c.department.title()} recovery", c.recovery_amount, c.remarks[:150]))
    for m in s.manual or []:
        (earnings if m["kind"] == "earning" else deductions).append(_line("manual", m["label"], m["amount"], "Added by HR"))

    s.earnings, s.deductions, s.claim_ids = earnings, deductions, [c.id for c in claims]
    s.total_earnings = round(sum(x["amount"] for x in earnings), 2)
    s.total_deductions = round(sum(x["amount"] for x in deductions), 2)
    s.net = round(s.total_earnings - s.total_deductions, 2)
    s.calculation = {"last_working_day": lwd.isoformat(), "components": comps, "months": months, "leave": leave_info, "gratuity": g,
                     "notice": {"days_short": short, "waived": case.notice_waived, "amount": notice}, "policy": pol, "notes": notes}
    s.computed_at = utcnow()
    if user:
        log(case, "Settlement calculated", icon="calculator", actor=user)
    db.flush()
    return s


def submit_settlement(db: Session, case: ExitCase, user: User) -> FnfSettlement:
    s = case.settlement
    if s is None or s.status != FnfStatus.DRAFT:
        raise AppError("Calculate the settlement first." if s is None else f"This settlement is already {s.status}.", code="bad_status")
    open_depts = [c.department for c in case.clearances if c.status != "cleared"]
    if open_depts:
        raise AppError(f"Clearance is pending: {', '.join(open_depts)}.", code="clearance_pending")
    if date.today() < case.last_working_day:
        raise AppError(f"Submit on or after the last working day ({fmt_date(case.last_working_day)}).", code="before_last_day")
    if user.employee_id == case.employee_id:
        raise AppError("You can't submit your own settlement.", code="self")
    compute_settlement(db, case)  # always approve up-to-date figures
    emp = case.employee
    manager = _employee_user(db, emp.manager_id)
    s.status = FnfStatus.PENDING
    log(case, "Settlement sent for approval", icon="send", actor=user)
    db.flush()
    req = approvals.submit(db, "fnf_settlement", requester=user, entity_type="fnf", entity_id=s.id, title=f"Full & final settlement: {emp.full_name}",
                           payload={"employee": f"{emp.full_name} ({emp.employee_code})", "last_working_day": case.last_working_day.isoformat(),
                                    "clearance": "Complete", "details": f"Compliance & Exit > Exits > {emp.full_name}"},
                           approver_context={"employee_manager": manager.id if manager else None})
    s.approval_request_id = req.id
    if req.status == "approved" and s.status == FnfStatus.PENDING:
        _finalise(db, s)
    db.flush()
    return s


def _finalise(db: Session, s: FnfSettlement) -> None:
    case = s.exit
    s.status, s.approved_at = FnfStatus.APPROVED, utcnow()
    for c in db.scalars(select(Claim).where(Claim.id.in_(s.claim_ids or [-1]), Claim.status == RequestStatus.APPROVED)):
        c.status, c.payroll_run_id = RequestStatus.PAID, None
    case.status, case.completed_at = ExitStatus.COMPLETED, utcnow()
    case.employee.status, case.employee.exit_date = EmployeeStatus.EXITED, case.last_working_day
    log(case, "Settlement approved", "Employee marked as exited.", tone="success", icon="circle-check")
    u = _employee_user(db, case.employee_id)
    if u:
        notifications.notify(db, [u.id], "Full & final settlement approved", "You can see the settlement and letters in Exit.",
                             link=f"/compliance-exit/exits/{case.id}", category="success")
    db.flush()


@approvals.on_decision("fnf_settlement", "fnf")
def _fnf_decided(db: Session, request) -> None:
    s = db.get(FnfSettlement, int(request.entity_id))
    if s is None or s.status != FnfStatus.PENDING or (s.approval_request_id not in (None, request.id)):
        return
    if request.status == "approved":
        _finalise(db, s)
    else:
        s.status, s.approval_request_id = FnfStatus.DRAFT, None
        log(s.exit, f"Settlement {request.status}", "Back to draft for changes.", tone="warning", icon="undo-2")
    db.flush()


# =========================================================================================
# Letters (7.10)
# =========================================================================================
LETTER_TITLES = {"relieving": "Relieving letter", "experience": "Experience letter"}
PLACEHOLDERS = {"employee_name": "Full name", "employee_first_name": "First name", "employee_code": "Employee code", "designation": "Designation",
                "department": "Department", "joining_date": "Date of joining", "last_working_day": "Last working day", "resignation_date": "Resignation date",
                "service_period": "Length of service", "company": "Company name", "hr_name": "Name of the HR sender", "today": "Today's date"}
DEFAULT_LETTERS = {
    "relieving": """Dear {employee_first_name},

This is with reference to your resignation dated {resignation_date}. We confirm that you are relieved from your duties as {designation} in the {department} department at {company} at the close of business on {last_working_day}.

You have completed the exit clearance formalities and handed over your responsibilities. Your full and final settlement has been processed as per company policy.

Please remember that your obligations of confidentiality continue after you leave the company.

We thank you for your contribution and wish you success in your future endeavours.

Yours sincerely,
{hr_name}
Human Resources, {company}""",
    "experience": """To whom it may concern,

This is to certify that {employee_name} (employee code {employee_code}) was employed with {company} from {joining_date} to {last_working_day}, a period of {service_period}.

At the time of leaving, {employee_name} held the position of {designation} in the {department} department.

During this period we found {employee_name} to be sincere, hardworking and professional. We wish {employee_first_name} all the best for the future.

Yours sincerely,
{hr_name}
Human Resources, {company}""",
}


def letter_template(db: Session, kind: str) -> ExitLetterTemplate:
    t = db.scalar(select(ExitLetterTemplate).where(ExitLetterTemplate.kind == kind))
    if t is None:
        t = ExitLetterTemplate(kind=kind, body=DEFAULT_LETTERS[kind])
        db.add(t)
        db.flush()
    return t


def letter_context(case: ExitCase, hr_name: str) -> dict:
    e = case.employee
    y, m, _ = service_length(e.joining_date, case.last_working_day)
    period = " and ".join(x for x in (f"{y} year{'s' if y != 1 else ''}" if y else "", f"{m} month{'s' if m != 1 else ''}" if m or not y else "") if x)
    return {"employee_name": e.full_name, "employee_first_name": e.first_name, "employee_code": e.employee_code,
            "designation": e.designation.name if e.designation else "Employee", "department": e.department.name if e.department else "General",
            "joining_date": fmt_date(e.joining_date), "last_working_day": fmt_date(case.last_working_day), "resignation_date": fmt_date(case.resignation_date),
            "service_period": period, "company": settings.company_name, "hr_name": hr_name, "today": fmt_date(date.today())}


def letter_pdf(case: ExitCase, kind: str, text: str) -> bytes:
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.set_margins(20, 18, 20)
    pdf.add_page()
    pdf.set_title(_latin1(f"{LETTER_TITLES[kind]} - {case.employee.full_name}"))
    pdf.set_font("Helvetica", "B", 16)
    pdf.set_text_color(6, 95, 70)
    pdf.cell(0, 9, _latin1(settings.company_name), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(75, 97, 87)
    pdf.cell(0, 5, _latin1(settings.company_address), new_x="LMARGIN", new_y="NEXT")
    pdf.set_draw_color(205, 219, 211)
    pdf.line(20, pdf.get_y() + 3, 190, pdf.get_y() + 3)
    pdf.ln(8)
    pdf.set_text_color(15, 42, 33)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, _latin1(f"Date: {fmt_date(date.today())}"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, _latin1(f"Ref: {kind[:3].upper()}/{case.employee.employee_code}/{case.id}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, LETTER_TITLES[kind], new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 10.5)
    for para in text.split("\n"):
        if para.strip():
            pdf.multi_cell(0, 5.8, _latin1(para), new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.ln(3)
    out = io.BytesIO()
    pdf.output(out)
    return out.getvalue()


def generate_letter(db: Session, case: ExitCase, kind: str, body: str, user: User) -> ExitLetter:
    if case.status != ExitStatus.COMPLETED:
        raise AppError("Letters are issued after the settlement is approved.", code="not_settled")
    text = fill(body, letter_context(case, user.full_name))
    f = documents.store_bytes(letter_pdf(case, kind, text), f"{LETTER_TITLES[kind].replace(' ', '_')}_{case.employee.employee_code}.pdf", allowed={"pdf"})
    doc = EmployeeDocument(employee_id=case.employee_id, category=f"{kind}_letter", original_filename=f.original_filename,
                           stored_filename=f.stored_filename, content_type=f.content_type, size_bytes=f.size_bytes, sha256=f.sha256, uploaded_by_id=user.id)
    db.add(doc)
    db.flush()
    letter = next((x for x in case.letters if x.kind == kind), None)
    if letter is None:
        letter = ExitLetter(kind=kind)
        case.letters.append(letter)
    old = db.get(EmployeeDocument, letter.document_id) if letter.document_id else None
    letter.body, letter.document_id, letter.generated_by_id = body, doc.id, user.id
    db.flush()
    if old:  # a regenerated letter replaces the previous PDF
        documents.delete_file(old)
        db.delete(old)
    log(case, f"{LETTER_TITLES[kind]} generated", icon="file-check", tone="success", actor=user)
    u = _employee_user(db, case.employee_id)
    if u:
        notifications.notify(db, [u.id], f"{LETTER_TITLES[kind]} ready", "Download it from your exit page or documents.", link=f"/compliance-exit/exits/{case.id}")
    db.flush()
    return letter


# =========================================================================================
# Contractor documents (7.5)
# =========================================================================================
def check_contractor_expiry(db: Session, today: date | None = None) -> int:
    """Notify HR once per document and expiry date, from 30 days before it expires. Caller commits."""
    today = today or date.today()
    docs = db.scalars(select(ContractorDocument).join(Contractor).where(
        Contractor.is_active.is_(True), ContractorDocument.expiry_date.is_not(None),
        ContractorDocument.expiry_date <= today + timedelta(days=EXPIRY_WARNING_DAYS))).all()
    sent = 0
    for d in docs:
        if d.notified_for == d.expiry_date:
            continue
        # Claim the row first so two servers never send the same alert.
        claimed = db.execute(update(ContractorDocument).where(
            ContractorDocument.id == d.id, (ContractorDocument.notified_for.is_(None)) | (ContractorDocument.notified_for != d.expiry_date))
            .values(notified_for=d.expiry_date).execution_options(synchronize_session=False))
        if not claimed.rowcount:
            continue
        db.refresh(d)
        days = (d.expiry_date - today).days
        when = f"expires on {fmt_date(d.expiry_date)} ({days} days)" if days >= 0 else f"expired on {fmt_date(d.expiry_date)}"
        notifications.notify_role(db, Role.HR.value, f"Contractor document {'expiring' if days >= 0 else 'expired'}: {d.contractor.name}",
                                  f"{d.doc_type.replace('_', ' ').title()} {d.reference} {when}.", link="/compliance-exit/contractors", category="warning")
        sent += 1
    db.flush()
    return sent
