"""
Monthly payroll (3.5, 3.8) and statutory files (7.1 - 7.4).

compute   salary structure x paid days (LOP from absences, half days and unpaid leave),
          + approved overtime (3.7) + approved claims (3.6, 3.9), - PF, ESIC, PT.
status    Draft -> Reviewed -> Locked. Only Draft runs are (re)computed. Locking generates
          payslip PDFs, the PF ECR file, the ESIC upload, PT and salary registers and the
          challans; claims become Paid. Only an Admin can unlock, with a reason (audit log).
"""
from __future__ import annotations

import calendar
import io
import logging
import textwrap
from collections import defaultdict
from datetime import date
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from app.core.config import settings
from app.core.errors import AppError
from app.db.base import utcnow
from app.models.employee import Employee
from app.models.payroll import (
    AttendanceDay, Challan, Claim, ComplianceFile, DayStatus, LeaveRequest, OvertimeEntry, PayProfile, PayrollRun, Payslip,
    RequestStatus, RunStatus,
)
from app.models.user import User
from app.services import audit, documents, notifications
from app.services.exports import safe_row
from app.services.payroll import statutory
from app.services.payroll.attendance import active_employees, daterange

logger = logging.getLogger(__name__)
COMPONENTS = ("basic", "hra", "special_allowance", "other_allowances")
LABELS = {"basic": "Basic", "hra": "HRA", "special_allowance": "Special allowance", "other_allowances": "Other allowances",
          "overtime": "Overtime", "reimbursements": "Reimbursements", "pf": "Provident Fund", "esic": "ESIC", "pt": "Professional Tax"}


def month_bounds(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def monthly_structure(emp: Employee, split: dict) -> tuple[dict, list[str]]:
    s = emp.salary_structure or {}
    comps = {k: float(s.get(k) or 0) for k in COMPONENTS}
    notes = []
    if not comps["basic"] and s.get("ctc_annual"):
        monthly = float(s["ctc_annual"]) / 12
        comps = {k: round(monthly * split.get(k, 0) / 100) for k in COMPONENTS}
        notes.append("Salary split derived from annual CTC (no component break-up on the employee)")
    return comps, notes


def employee_month(db: Session, emp: Employee, year: int, month: int, rules: dict, profile: PayProfile | None,
                   claims: list[Claim], ot_minutes: int, attendance: list[AttendanceDay], unpaid_leave_days: float) -> dict:
    """Pure-ish calculation for one employee (everything it needs is passed in)."""
    start, end = month_bounds(year, month)
    dim = (end - start).days + 1
    first = max(start, emp.joining_date)
    last = min(end, emp.exit_date) if emp.exit_date else end
    employed = max(0, (last - first).days + 1)
    comps, notes = monthly_structure(emp, rules["payroll"]["fallback_split"])
    if attendance:
        absent = sum(1 for a in attendance if a.status == DayStatus.ABSENT)
        half = sum(1 for a in attendance if a.status == DayStatus.HALF_DAY)
        lop = absent + 0.5 * half + unpaid_leave_days
    else:
        lop = unpaid_leave_days
        notes.append("No attendance recorded this month - paid in full (except unpaid leave)")
    if employed < dim:
        notes.append(f"Employed {employed} of {dim} days this month")
    lop = min(lop, employed)
    paid_days = employed - lop
    factor = paid_days / dim
    earnings = {k: statutory.rupees(v * factor) for k, v in comps.items()}
    pr = rules["payroll"]
    hourly = sum(comps.get(k, 0) for k in pr["ot_components"]) / pr["ot_month_hours"]
    earnings["overtime"] = statutory.rupees(hourly * pr["ot_multiplier"] * ot_minutes / 60)
    earnings["reimbursements"] = statutory.rupees(sum(c.amount_approved or 0 for c in claims))
    gross = sum(v for k, v in earnings.items() if k != "reimbursements")
    pf_wages = sum(earnings.get(k, 0) for k in rules["pf"]["wage_components"])
    pf = statutory.pf(pf_wages, rules["pf"], applicable=profile.pf_applicable if profile else True)
    fixed_gross = sum(comps.values())
    eligible = statutory.esic_eligible(fixed_gross, rules["esic"])
    esic = statutory.esic(gross, rules["esic"], eligible=eligible)
    state = statutory.pt_state(rules["pt"], (profile.pt_state if profile else None) or (emp.site.state if emp.site else None))
    pt = statutory.professional_tax(gross, rules["pt"], state, month)
    deductions = {"pf": pf["employee"], "esic": esic["employee"], "pt": pt}
    net = gross + earnings["reimbursements"] - sum(deductions.values())
    return {
        "days_in_month": dim, "paid_days": round(paid_days, 2), "lop_days": round(lop, 2), "earnings": earnings, "deductions": deductions,
        "employer": {"eps": pf["eps"], "epf_diff": pf["epf_diff"], "edli": pf["edli"], "pf_admin": pf["admin"], "esic": esic["employer"]},
        "statutory": {**{k: pf[k] for k in ("pf_wages", "epf_wages", "eps_wages", "edli_wages")}, "esic_wages": esic["esic_wages"],
                      "esic_eligible": eligible, "pt_state": state, "ot_hours": round(ot_minutes / 60, 2),
                      "uan": profile.uan if profile else None, "esic_number": profile.esic_number if profile else None},
        "gross": gross, "net_pay": max(0, net), "notes": notes,
    }


def rules_for(db: Session, year: int, month: int) -> dict:
    _, end = month_bounds(year, month)
    return {k: statutory.get(db, k, end) for k in ("pf", "esic", "pt", "payroll")}


def _ensure(run: PayrollRun, *allowed: str) -> None:
    if run.status not in allowed:
        raise AppError(f"This payroll run is {run.status}. " + ("Only an Admin can unlock it." if run.status == RunStatus.LOCKED else ""),
                       code="bad_status")


def gather(db: Session, ids: set[int], start: date, end: date) -> dict:
    """Payroll inputs for a month: pay profiles, attendance, approved overtime minutes and unpaid leave days per employee."""
    profiles = {p.employee_id: p for p in db.scalars(select(PayProfile).where(PayProfile.employee_id.in_(ids or {-1}))).unique()}
    att = defaultdict(list)
    for a in db.scalars(select(AttendanceDay).where(AttendanceDay.employee_id.in_(ids or {-1}), AttendanceDay.day >= start,
                                                    AttendanceDay.day <= end)).unique():
        att[a.employee_id].append(a)
    ot = defaultdict(int)
    for o in db.scalars(select(OvertimeEntry).where(OvertimeEntry.employee_id.in_(ids or {-1}), OvertimeEntry.status == RequestStatus.APPROVED,
                                                    OvertimeEntry.day >= start, OvertimeEntry.day <= end)).unique():
        ot[o.employee_id] += o.minutes
    unpaid = defaultdict(float)
    for lr in db.scalars(select(LeaveRequest).where(LeaveRequest.employee_id.in_(ids or {-1}), LeaveRequest.status == RequestStatus.APPROVED,
                                                    LeaveRequest.start_date <= end, LeaveRequest.end_date >= start)).unique():
        if not lr.leave_type.paid:
            leave_days = {a.day for a in att[lr.employee_id] if a.status == DayStatus.LEAVE}
            overlap = sum(1 for d in daterange(max(lr.start_date, start), min(lr.end_date, end)) if d in leave_days)
            unpaid[lr.employee_id] += 0.5 if lr.half_day and overlap else overlap
    return {"profiles": profiles, "attendance": att, "overtime": ot, "unpaid": unpaid}


def compute(db: Session, run: PayrollRun) -> PayrollRun:
    _ensure(run, RunStatus.DRAFT)
    start, end = month_bounds(run.year, run.month)
    rules = rules_for(db, run.year, run.month)
    for c in db.scalars(select(Claim).where(Claim.payroll_run_id == run.id)):
        c.payroll_run_id = None
    run.payslips.clear()
    db.flush()
    emps = [e for e in active_employees(db, start, end, options=(undefer(Employee.salary_structure),)) if e.salary_structure and (e.exit_date is None or e.exit_date >= start)]
    ids = {e.id for e in emps}
    inputs = gather(db, ids, start, end)
    profiles, att, ot, unpaid = inputs["profiles"], inputs["attendance"], inputs["overtime"], inputs["unpaid"]
    from app.services.exits import held_employees  # imported here: exits depends on this module

    held = held_employees(db, run.year, run.month)
    claims = defaultdict(list)
    for c in db.scalars(select(Claim).where(Claim.employee_id.in_((ids - held) or {-1}), Claim.status == RequestStatus.APPROVED,
                                            Claim.payroll_run_id.is_(None), Claim.bill_date <= end)).unique():
        claims[c.employee_id].append(c)
        c.payroll_run_id = run.id
    totals = defaultdict(float)
    for emp in emps:
        r = employee_month(db, emp, run.year, run.month, rules, profiles.get(emp.id), claims[emp.id], ot[emp.id],
                           att[emp.id], unpaid[emp.id])
        if emp.id in held:
            r["statutory"]["held_for_fnf"] = True
            r["notes"].append("Pay held - paid through full and final settlement")
            totals["held"] += r["net_pay"]
        run.payslips.append(Payslip(employee_id=emp.id, **r))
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
    run.settings_used = rules
    run.computed_at = utcnow()
    db.flush()
    return run


def review(db: Session, run: PayrollRun, user: User) -> None:
    _ensure(run, RunStatus.DRAFT)
    if not run.payslips:
        raise AppError("Compute the payroll before marking it reviewed.", code="empty_run")
    run.status, run.reviewed_by_id, run.reviewed_at = RunStatus.REVIEWED, user.id, utcnow()


def reopen(db: Session, run: PayrollRun) -> None:
    _ensure(run, RunStatus.REVIEWED)
    run.status, run.reviewed_by_id, run.reviewed_at = RunStatus.DRAFT, None, None


def lock(db: Session, run: PayrollRun, user: User) -> None:
    _ensure(run, RunStatus.REVIEWED)
    from app.services.exits import held_employees

    held = held_employees(db, run.year, run.month)
    stale = [s.employee.full_name for s in run.payslips if bool((s.statutory or {}).get("held_for_fnf")) != (s.employee_id in held)]
    if stale:
        raise AppError(f"Exits changed after this run was computed ({', '.join(stale[:5])}). Reopen and recompute it before locking.", code="recompute")
    run.status, run.locked_by_id, run.locked_at = RunStatus.LOCKED, user.id, utcnow()
    for slip in run.payslips:
        f = documents.store_bytes(payslip_pdf(slip, run), f"Payslip_{slip.employee.employee_code}_{run.year}-{run.month:02d}.pdf", allowed={"pdf"})
        slip.stored_filename = f.stored_filename
    for c in db.scalars(select(Claim).where(Claim.payroll_run_id == run.id)):
        c.status = RequestStatus.PAID
    generate_files(db, run)
    users = db.scalars(select(User).where(User.employee_id.in_([s.employee_id for s in run.payslips] or [-1]), User.is_active.is_(True))).all()
    notifications.notify(db, {u.id for u in users} - {user.id}, f"Payslip ready: {calendar.month_name[run.month]} {run.year}",
                         "Your payslip is available to download.", link="/attendance-payroll/payslips", category="info", email=False)
    db.flush()


def unlock(db: Session, run: PayrollRun, user: User, reason: str) -> None:
    _ensure(run, RunStatus.LOCKED)
    if not reason or len(reason.strip()) < 5:
        raise AppError("Give a reason for unlocking (it is kept in the audit log).", code="reason_required")
    audit.log_event(db, "unlock", "pay_runs", run.id, details={"reason": reason.strip(), "period": f"{run.year}-{run.month:02d}"})
    for f in list(run.files):
        documents.delete_file(f)
        run.files.remove(f)
    for slip in run.payslips:
        if slip.stored_filename:
            documents.delete_file(SimpleNamespace(stored_filename=slip.stored_filename))
            slip.stored_filename = None
    for c in db.scalars(select(Claim).where(Claim.payroll_run_id == run.id, Claim.status == RequestStatus.PAID)):
        c.status = RequestStatus.APPROVED
    run.status, run.locked_by_id, run.locked_at = RunStatus.REVIEWED, None, None
    db.flush()


def email_payslips(db: Session, run: PayrollRun) -> int:
    _ensure(run, RunStatus.LOCKED)
    sent = 0
    period = f"{calendar.month_name[run.month]} {run.year}"
    for slip in run.payslips:
        emp = slip.employee
        if not emp.email or not slip.stored_filename or (slip.statutory or {}).get("held_for_fnf"):
            continue
        body = (f"Dear {emp.first_name},\n\nYour payslip for {period} is attached. Net pay: INR {slip.net_pay:,.0f}.\n\n"
                f"You can also download it any time from HRMS.\n\nRegards,\nPayroll team\n{settings.company_name}")
        notifications.queue_email(db, notifications.Email(
            to=emp.email, subject=f"Payslip for {period}", text=body, html=notifications.render_email_html(f"Payslip for {period}", body, None),
            attachments=(notifications.Attachment(f"Payslip_{run.year}-{run.month:02d}.pdf", documents.read_bytes(slip.stored_filename), "application/pdf"),)))
        slip.emailed_at = utcnow()
        sent += 1
    run.payslips_emailed_at = utcnow()
    db.flush()
    return sent


# ---------------------------------------------------------------------------
# Documents: payslip PDF, ECR, ESIC, registers, challans
# ---------------------------------------------------------------------------
def _latin1(s) -> str:
    return str(s).replace("₹", "Rs. ").replace("–", "-").replace("—", "-").encode("latin-1", "replace").decode("latin-1")


def _money(v) -> str:
    return f"{float(v):,.2f}"


def _put(pdf, x: float, y: float, value, width: float = 0.0, *, right: bool = False) -> None:
    """One line of text. Far quicker than cell(), which matters when a run has thousands of payslips."""
    text = _latin1(value)
    pdf.text(x + width - 1 - pdf.get_string_width(text) if right else x, y, text)


def payslip_pdf(slip: Payslip, run: PayrollRun) -> bytes:
    from fpdf import FPDF

    emp, st, er = slip.employee, slip.statutory or {}, slip.employer or {}
    pdf = FPDF()
    pdf.set_auto_page_break(False)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    _put(pdf, 10, 16, settings.company_name)
    pdf.set_font("Helvetica", "B", 12)
    _put(pdf, 10, 33, f"Payslip for {calendar.month_name[run.month]} {run.year}")
    info = [("Employee", emp.full_name), ("Employee code", emp.employee_code),
            ("Designation", emp.designation.name if emp.designation else "-"), ("Department", emp.department.name if emp.department else "-"),
            ("Days in month", slip.days_in_month), ("Paid days", f"{slip.paid_days:g}"), ("LOP days", f"{slip.lop_days:g}"),
            ("UAN", st.get("uan") or "-"), ("ESIC IP no.", st.get("esic_number") or "-"), ("PT state", st.get("pt_state") or "-")]
    places = [(10 + 95 * (i % 2), 42 + 6 * (i // 2)) for i in range(len(info))]
    pdf.set_font("Helvetica", "B", 9)
    for (x, y), (label, _) in zip(places, info):
        _put(pdf, x, y, label)
    pdf.set_font("Helvetica", "", 9)
    _put(pdf, 10, 22, settings.company_address)
    for (x, y), (_, value) in zip(places, info):
        _put(pdf, x + 30, y, str(value)[:38])

    earnings = [(LABELS[k], v) for k, v in slip.earnings.items() if v]
    deductions = [(LABELS[k], v) for k, v in slip.deductions.items() if v]
    count = max(len(earnings), len(deductions), 1)
    top, head, line = 74.0, 7.0, 6.0  # the table: a heading, a line per amount and the totals
    end = top + head + count * line + head
    pdf.set_fill_color(232, 242, 236)
    pdf.rect(10, top, 190, head, style="F")
    for y in (top, top + head, *(top + head + line * n for n in range(1, count)), end - head, end):
        pdf.line(10, y, 200, y)
    for x in (10, 75, 105, 170, 200):
        pdf.line(x, top, x, end)
    for x, rows in ((10, earnings), (105, deductions)):
        for n, (label, amount) in enumerate(rows):
            y = top + head + n * line + 4.2
            _put(pdf, x + 1, y, label)
            _put(pdf, x + 65, y, _money(amount), 30, right=True)
    pdf.set_font("Helvetica", "B", 9)
    totals = (("Total earnings", slip.gross + slip.earnings.get("reimbursements", 0)), ("Total deductions", sum(slip.deductions.values())))
    for x, title, (label, amount) in zip((10, 105), ("Earnings", "Deductions"), totals):
        _put(pdf, x + 1, top + 4.8, title)
        _put(pdf, x + 65, top + 4.8, "Amount (Rs.)", 30, right=True)
        _put(pdf, x + 1, end - 2.2, label)
        _put(pdf, x + 65, end - 2.2, _money(amount), 30, right=True)
    pdf.set_font("Helvetica", "B", 12)
    _put(pdf, 10, end + 10, f"Net pay: Rs. {_money(slip.net_pay)}")
    pdf.set_font("Helvetica", "", 8)
    text = [f"Employer contributions (not part of take-home): EPS Rs. {_money(er.get('eps', 0))}, EPF Rs. {_money(er.get('epf_diff', 0))}, "
            f"EDLI Rs. {_money(er.get('edli', 0))}, ESIC Rs. {_money(er.get('esic', 0))}.", *(f"Note: {n}" for n in slip.notes or []),
            "This is a computer-generated payslip and does not need a signature."]
    for n, row in enumerate(r for t in text for r in textwrap.wrap(t, 120)):
        _put(pdf, 10, end + 17 + 4.5 * n, row)
    return bytes(pdf.output())


def ecr_text(run: PayrollRun) -> tuple[str, list[str]]:
    """EPFO ECR 2.0 text: one member per line, fields joined with #~#."""
    lines, skipped = [], []
    for s in sorted(run.payslips, key=lambda s: s.employee.employee_code):
        st = s.statutory or {}
        if not st.get("pf_wages"):
            continue
        if not st.get("uan"):
            skipped.append(f"{s.employee.employee_code} {s.employee.full_name}: no UAN")
            continue
        ncp = int(round(s.lop_days))
        fields = [st["uan"], s.employee.full_name.upper(), statutory.rupees(s.gross), st["epf_wages"], st["eps_wages"], st["edli_wages"],
                  s.deductions["pf"], s.employer["eps"], s.employer["epf_diff"], ncp, 0]
        lines.append("#~#".join(str(f) for f in fields))
    return "\n".join(lines) + ("\n" if lines else ""), skipped


def _xlsx(headers: list[str], rows: list[list], title: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append(safe_row(r))
    for i, h in enumerate(headers, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = max(12, min(40, len(h) + 4))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def esic_xlsx(run: PayrollRun) -> tuple[bytes, list[str]]:
    rows, skipped = [], []
    for s in sorted(run.payslips, key=lambda s: s.employee.employee_code):
        st = s.statutory or {}
        if not st.get("esic_eligible"):
            continue
        if not st.get("esic_number"):
            skipped.append(f"{s.employee.employee_code} {s.employee.full_name}: no ESIC IP number")
            continue
        zero_reason = "" if s.paid_days else 1  # 1 = without reason (ESIC reason codes)
        rows.append([st["esic_number"], s.employee.full_name, int(round(s.paid_days)), st["esic_wages"], zero_reason, ""])
    headers = ["IP Number (10 Digits)", "IP Name (Only alphabets and space)", "No of Days for which wages paid/payable during the month",
               "Total Monthly Wages", "Reason Code for Zero workings days", "Last Working Day"]
    return _xlsx(headers, rows, "ESIC"), skipped


def registers(run: PayrollRun) -> tuple[bytes, bytes]:
    slips = sorted(run.payslips, key=lambda s: s.employee.employee_code)
    pt_rows = [[s.employee.employee_code, s.employee.full_name, (s.statutory or {}).get("pt_state"), s.gross, s.deductions["pt"]] for s in slips]
    pt = _xlsx(["Employee code", "Name", "State", "Gross wages", "Professional Tax"], pt_rows, "PT register")
    heads = ["Employee code", "Name", "Days", "Paid days", "LOP", *[LABELS[k] for k in (*COMPONENTS, "overtime", "reimbursements")],
             "Gross", "PF (employee)", "ESIC (employee)", "PT", "Net pay", "EPS", "EPF (employer)", "EDLI", "PF admin", "ESIC (employer)"]
    rows = [[s.employee.employee_code, s.employee.full_name, s.days_in_month, s.paid_days, s.lop_days,
             *[s.earnings.get(k, 0) for k in (*COMPONENTS, "overtime", "reimbursements")], s.gross, s.deductions["pf"], s.deductions["esic"],
             s.deductions["pt"], s.net_pay, s.employer.get("eps", 0), s.employer.get("epf_diff", 0), s.employer.get("edli", 0),
             s.employer.get("pf_admin", 0), s.employer.get("esic", 0)] for s in slips]
    return pt, _xlsx(heads, rows, "Salary register")


def register_pdf(run: PayrollRun) -> bytes:
    from fpdf import FPDF

    cols = [("Code", 24), ("Name", 56), ("Paid days", 20), ("Gross", 28), ("PF", 22), ("ESIC", 20), ("PT", 16), ("Reimb.", 24), ("Net pay", 30), ("Employer PF+ESIC", 36)]
    edges = [10 + sum(w for _, w in cols[:i]) for i in range(len(cols) + 1)]
    pdf = FPDF(orientation="L")
    pdf.set_auto_page_break(False)
    line, per_page = 5.5, 31

    def heading() -> None:
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 13)
        _put(pdf, 10, 15, f"{settings.company_name} - Salary register {calendar.month_name[run.month]} {run.year}")
        pdf.set_font("Helvetica", "B", 8)
        for x, (name, _) in zip(edges, cols):
            _put(pdf, x + 1, 23, name)
        pdf.set_font("Helvetica", "", 8)

    slips = sorted(run.payslips, key=lambda s: s.employee.employee_code)
    for start in range(0, max(1, len(slips)), per_page):
        heading()
        rows = slips[start:start + per_page]
        for n in range(len(rows) + 2):
            pdf.line(10, 19 + line * n, edges[-1], 19 + line * n)
        for x in edges:
            pdf.line(x, 19, x, 19 + line * (len(rows) + 1))
        for n, s in enumerate(rows, start=1):
            er, y = s.employer or {}, 23 + line * n
            _put(pdf, edges[0] + 1, y, s.employee.employee_code)
            _put(pdf, edges[1] + 1, y, s.employee.full_name[:34])
            amounts = (f"{s.paid_days:g}", _money(s.gross), _money(s.deductions["pf"]), _money(s.deductions["esic"]), _money(s.deductions["pt"]),
                       _money(s.earnings.get("reimbursements", 0)), _money(s.net_pay), _money(er.get("eps", 0) + er.get("epf_diff", 0) + er.get("esic", 0)))
            for i, v in enumerate(amounts, start=2):
                _put(pdf, edges[i], y, v, cols[i][1], right=True)
    t = run.totals or {}
    pdf.set_font("Helvetica", "B", 9)
    summary = (f"Employees {int(t.get('employees', 0))} | Gross Rs. {_money(t.get('gross', 0))} | Net Rs. {_money(t.get('net_pay', 0))} | "
               f"PF Rs. {_money(t.get('pf_employee', 0) + t.get('pf_employer', 0))} | ESIC Rs. {_money(t.get('esic_employee', 0) + t.get('esic_employer', 0))} | PT Rs. {_money(t.get('pt', 0))}")
    _put(pdf, 10, 23 + line * (len(slips) - (max(1, len(slips)) - 1) // per_page * per_page + 1) + 2, summary)
    return bytes(pdf.output())


def generate_files(db: Session, run: PayrollRun) -> None:
    for f in list(run.files):
        documents.delete_file(f)
        run.files.remove(f)
    period = f"{run.year}-{run.month:02d}"
    ecr, ecr_skipped = ecr_text(run)
    esic_bytes, esic_skipped = esic_xlsx(run)
    pt, salary = registers(run)
    outputs = [("pf_ecr", f"ECR_{period}.txt", ecr.encode("utf-8")), ("esic", f"ESIC_contribution_{period}.xlsx", esic_bytes),
               ("pt_register", f"PT_register_{period}.xlsx", pt), ("salary_register", f"Salary_register_{period}.xlsx", salary),
               ("salary_register_pdf", f"Salary_register_{period}.pdf", register_pdf(run))]
    for kind, name, data in outputs:
        f = documents.store_bytes(data, name)
        run.files.append(ComplianceFile(kind=kind, original_filename=f.original_filename, stored_filename=f.stored_filename,
                                        content_type=f.content_type, size_bytes=f.size_bytes, sha256=f.sha256))
    t = run.totals
    _, end = month_bounds(run.year, run.month)
    due = date(end.year + (end.month == 12), 1 if end.month == 12 else end.month + 1, 15)
    amounts = {"pf": t.get("pf_employee", 0) + t.get("pf_employer", 0) + t.get("edli_admin", 0),
               "esic": t.get("esic_employee", 0) + t.get("esic_employer", 0), "pt": t.get("pt", 0)}
    existing = {c.kind: c for c in run.challans}
    for kind, amount in amounts.items():
        if kind in existing:
            existing[kind].amount = round(amount, 2)
        else:
            run.challans.append(Challan(kind=kind, amount=round(amount, 2), due_date=due))
    run.settings_used = {**(run.settings_used or {}), "file_warnings": ecr_skipped + esic_skipped}
    db.flush()
