"""Exit management: last working day, F&F, gratuity, leave encashment, clearance, letters, contractors and permissions."""
from __future__ import annotations

import copy
import io
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.core.permissions import Role
from app.models import (
    AttendanceDay, Claim, ContractorDocument, DayStatus, Designation, Employee, EmployeeDocument, ExitCase, ExitInterview, LeaveBalance, LeaveType,
    Notification, PayrollRun, Payslip,
)
from app.services import app_settings
from app.services import exits as ex
from app.services.payroll import payroll as pay
from tests.conftest import login, make_employee, make_user

A = "/api/v1/exit"
POL = app_settings.DEFAULTS["exit_policy"]
G, E = POL["gratuity"], POL["encashment"]
COMPS = {"basic": 26000.0, "hra": 10000.0, "special_allowance": 4000.0, "other_allowances": 0.0}
SALARY = {"basic": 26000, "hra": 10000, "special_allowance": 4000, "ctc_annual": 480000}
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"


@pytest.fixture
def org(db, client):
    se = db.scalar(select(Designation).where(Designation.code == "SE"))
    ceo = make_employee(db, first_name="Chief")
    boss = make_employee(db, manager=ceo, first_name="Vikram", salary_structure=SALARY)
    staff = make_employee(db, manager=boss, first_name="Asha", last_name="Patel", designation_id=se.id, joining_date=date(2016, 1, 1), salary_structure=SALARY)
    peer = make_employee(db, manager=boss, first_name="Ravi", salary_structure=SALARY)
    users = {"hr": make_user(db, Role.HR), "hr2": make_user(db, Role.HR), "manager": make_user(db, Role.MANAGER, employee=boss),
             "ceo": make_user(db, Role.MANAGER, employee=ceo), "other_mgr": make_user(db, Role.MANAGER, employee=make_employee(db)),
             "employee": make_user(db, Role.EMPLOYEE, employee=staff), "peer": make_user(db, Role.EMPLOYEE, employee=peer), "admin": make_user(db, Role.ADMIN)}
    out = {k: login(client, u.email) for k, u in users.items()}
    out.update(users=users, boss=boss, staff=staff, peer_emp=peer)
    return out


def approve(client, org, request_id, *who):
    for w in who:
        r = client.post(f"/api/v1/approvals/{request_id}/approve", json={"comment": "ok"}, headers=org[w])
        assert r.status_code == 200, (w, r.text)


def resigned(client, org, **body):
    r = client.post(f"{A}/resign", json={"reason": "New role", **body}, headers=org["employee"])
    assert r.status_code == 201, r.text
    return r.json()


def accepted(client, org):
    c = resigned(client, org)
    approve(client, org, c["approval_request_id"], "manager", "ceo", "hr")
    return client.get(f"{A}/cases/{c['id']}", headers=org["hr"]).json()


def last_day(client, org, cid, day, **kw):
    return client.patch(f"{A}/cases/{cid}/last-day", json={"last_working_day": day.isoformat(), **kw}, headers=org["hr"])


def clear_all(client, org, case, recovery=None):
    for c in case["clearances"]:
        body = {"items": [{"text": i["text"], "done": True} for i in c["items"]], "cleared": True}
        if recovery and c["department"] == "it":
            body["recovery_amount"] = recovery
        r = client.patch(f"{A}/clearances/{c['id']}", json=body, headers=org["hr"])
        assert r.status_code == 200, r.text


# ---- Last working day (7.7) -------------------------------------------------------------------
def test_last_working_day_calendar_edges():
    assert ex.last_working_day(date(2026, 12, 1), 60) == date(2027, 1, 30)
    assert ex.last_working_day(date(2026, 12, 1), 0) == date(2026, 12, 1)
    assert ex.last_working_day(date(2028, 1, 31), 30) == date(2028, 3, 1)  # leap February
    assert ex.add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)


def test_notice_days_probation_designation_default(db):
    se = db.scalar(select(Designation).where(Designation.code == "SE"))
    emp = Employee(joining_date=date(2026, 1, 1), designation=se)
    pol = {**POL, "notice_by_designation": {"SE": 90}}
    assert ex.notice_days(emp, date(2026, 6, 30), pol) == 15  # last day of probation
    assert ex.notice_days(emp, date(2026, 7, 1), pol) == 90   # probation over
    assert ex.notice_days(emp, date(2026, 7, 1), POL) == 60
    assert ex.notice_days(emp, date(2026, 1, 2), {**pol, "probation_months": 0}) == 90
    assert ex.notice_days(Employee(joining_date=date(2020, 1, 1)), date(2026, 1, 1), {**POL, "notice_by_designation": {"SE": 0}}) == 60


def test_resignation_flow_sets_notice_status(client, org, db):
    p = client.get(f"{A}/preview", headers=org["employee"]).json()
    assert p["notice_days"] == 60 and p["last_working_day"] == (date.today() + timedelta(days=60)).isoformat()
    c = resigned(client, org)
    assert c["status"] == "pending" and c["last_working_day"] == p["last_working_day"]
    assert client.post(f"{A}/resign", json={}, headers=org["employee"]).status_code == 400  # only one open exit
    db.expire_all()
    assert db.get(Employee, org["staff"].id).status == "active"
    approve(client, org, c["approval_request_id"], "manager", "ceo")
    assert client.get(f"{A}/cases/{c['id']}", headers=org["employee"]).json()["status"] == "pending"
    approve(client, org, c["approval_request_id"], "hr")
    db.expire_all()
    emp = db.get(Employee, org["staff"].id)
    assert emp.status == "notice" and emp.exit_date.isoformat() == c["last_working_day"]
    out = client.get(f"{A}/cases/{c['id']}", headers=org["employee"]).json()
    assert [x["department"] for x in out["clearances"]] == ["it", "finance", "admin", "manager"]
    assert [e["title"] for e in out["events"]] == ["Resignation submitted", "Exit accepted"]


def test_reject_withdraw_and_cancel(client, org, db):
    c = resigned(client, org)
    r = client.post(f"/api/v1/approvals/{c['approval_request_id']}/reject", json={"comment": "Please stay"}, headers=org["manager"])
    assert r.status_code == 200
    assert client.get(f"{A}/cases/{c['id']}", headers=org["employee"]).json()["status"] == "rejected"
    c = resigned(client, org)
    assert client.post(f"{A}/cases/{c['id']}/withdraw", headers=org["manager"]).status_code == 403
    assert client.post(f"{A}/cases/{c['id']}/withdraw", headers=org["employee"]).json()["status"] == "withdrawn"
    c = accepted(client, org)
    assert client.post(f"{A}/cases/{c['id']}/withdraw", headers=org["employee"]).status_code == 403  # HR decides once accepted
    assert client.post(f"{A}/cases/{c['id']}/withdraw", headers=org["hr"]).json()["status"] == "withdrawn"
    db.expire_all()
    emp = db.get(Employee, org["staff"].id)
    assert emp.status == "active" and emp.exit_date is None


def test_free_form_resignation_request_is_ignored(client, org, db):
    r = client.post("/api/v1/approvals", json={"workflow_code": "resignation", "entity_type": "manual_request", "entity_id": "1", "title": "x"}, headers=org["employee"])
    assert r.status_code == 201
    approve(client, org, r.json()["id"], "manager", "ceo", "hr")
    db.expire_all()
    assert db.get(Employee, org["staff"].id).status == "active" and db.scalar(select(ExitCase)) is None


def test_managers_can_resign_too_and_requested_day_is_validated(client, org):
    assert client.post(f"{A}/resign", json={}, headers=org["manager"]).status_code == 201
    bad = client.post(f"{A}/resign", json={"requested_last_day": "2020-01-01"}, headers=org["employee"])
    assert bad.status_code == 400
    assert client.post(f"{A}/resign", json={}, headers=org["admin"]).status_code == 400  # no employee record


# ---- Gratuity ---------------------------------------------------------------------------------
def test_service_length():
    assert ex.service_length(date(2020, 1, 1), date(2024, 12, 31)) == (5, 0, 0)
    assert ex.service_length(date(2020, 1, 1), date(2024, 12, 30)) == (4, 11, 30)
    assert ex.service_length(date(2020, 2, 29), date(2021, 2, 27))[:2] == (1, 0)
    assert ex.service_length(date(2026, 1, 10), date(2026, 1, 5)) == (0, 0, 0)


@pytest.mark.parametrize("last, years, amount", [
    (date(2025, 12, 31), 10, 150000),   # exactly 10 years: 26000 x 15/26 x 10
    (date(2026, 6, 30), 10, 150000),    # 10 years 6 months exactly: not more than 6 months, not rounded up
    (date(2026, 7, 1), 11, 165000),     # 10 years 6 months 1 day: rounded up
    (date(2026, 5, 31), 10, 150000),
])
def test_gratuity_rounding(last, years, amount):
    g = ex.gratuity(COMPS, date(2016, 1, 1), last, G)
    assert (g["service_years"], g["amount"], g["eligible"]) == (years, amount, True)


def test_gratuity_eligibility_cap_and_config():
    joined = date(2021, 1, 1)
    below = ex.gratuity(COMPS, joined, date(2025, 12, 30), G)  # one day short of five years
    assert below["eligible"] is False and below["amount"] == 0
    assert ex.gratuity(COMPS, joined, date(2025, 12, 31), G)["amount"] == 75000
    assert ex.gratuity(COMPS, joined, date(2025, 12, 30), G, waive_minimum=True)["amount"] == 75000  # death: 4y 11m rounds to 5
    assert ex.gratuity(COMPS, joined, date(2021, 3, 1), G, waive_minimum=True)["amount"] == 0  # two months of service
    capped = ex.gratuity({"basic": 500000.0}, date(2000, 1, 1), date(2029, 12, 31), G)
    assert capped["amount"] == 2_000_000 and capped["capped"]
    assert ex.gratuity({"basic": 500000.0}, date(2000, 1, 1), date(2029, 12, 31), {**G, "cap": 0})["amount"] == 8653846  # 0 = no cap
    assert ex.gratuity(COMPS, joined, date(2030, 12, 31), {**G, "enabled": False})["amount"] == 0
    assert ex.gratuity(COMPS, joined, date(2025, 12, 31), {**G, "wage_components": ["basic", "hra"], "month_days": 30})["amount"] == 90000
    assert ex.gratuity({"basic": 10000.0, "hra": 30000.0}, joined, date(2025, 12, 31), {**G, "min_wage_percent": 50})["wages"] == 20000


# ---- Leave encashment and notice recovery -----------------------------------------------------
def test_leave_encashment_edges():
    cfg = {**E, "month_days": 26}
    assert ex.leave_encashment(10, COMPS, cfg) == {"days": 10, "recover_days": 0, "rate": 1000.0, "amount": 10000, "recovery": 0}
    assert ex.leave_encashment(60, COMPS, cfg)["days"] == 45  # capped
    assert ex.leave_encashment(0, COMPS, cfg)["amount"] == 0
    assert ex.leave_encashment(2.5, COMPS, cfg)["amount"] == 2500
    neg = ex.leave_encashment(-3, COMPS, cfg)
    assert neg["amount"] == 0 and neg["recovery"] == 3000
    assert ex.leave_encashment(-3, COMPS, {**cfg, "recover_negative": False})["recovery"] == 0
    assert ex.leave_encashment(10, COMPS, {**cfg, "enabled": False})["amount"] == 0


def test_notice_recovery():
    assert ex.notice_recovery(15, COMPS, 30) == 20000
    assert ex.notice_recovery(0, COMPS, 30) == 0


def test_leave_balance_carries_into_the_year_of_exit(db, org):
    el = db.scalar(select(LeaveType).where(LeaveType.code == "EL"))
    today = date.today()
    db.add(LeaveBalance(employee_id=org["staff"].id, leave_type_id=el.id, year=today.year, opening=0, adjusted=20, used=0))
    db.commit()
    prev = ex.leave_svc.balance(db, org["staff"].id, el, today.year, date(today.year, 12, 31))["available"]
    nxt = ex.leave_available(db, org["staff"], el, date(today.year + 1, 1, 15))
    assert nxt == pytest.approx(min(prev, el.carry_forward_max) + el.annual_quota / 12)


# ---- Full and final settlement (7.9) ----------------------------------------------------------
def exit_on(client, org, day, **kw):
    c = accepted(client, org)
    # move the resignation back so any last day is allowed
    from app.db.session import SessionLocal
    with SessionLocal() as s:
        case = s.get(ExitCase, c["id"])
        case.resignation_date = day - timedelta(days=60)
        case.policy_last_day = day
        s.commit()
    r = last_day(client, org, c["id"], day, **kw)
    assert r.status_code == 200, r.text
    return r.json()


def lines(case, kind="earnings"):
    return {x["label"]: x["amount"] for x in case["settlement"][kind]}


def test_settlement_amounts_end_to_end(client, org, db):
    day = date.today()
    c = exit_on(client, org, day)
    el = db.scalar(select(LeaveType).where(LeaveType.code == "EL"))
    bal = ex.leave_svc.balance(db, org["staff"].id, el, day.year, day)["available"]
    db.add(Claim(employee_id=org["staff"].id, kind="reimbursement", category="internet", bill_date=day, amount_claimed=900, amount_eligible=900,
                 amount_approved=900, status="approved"))
    db.commit()
    clear_all(client, org, c, recovery=1500)
    out = client.post(f"{A}/cases/{c['id']}/settlement", headers=org["hr"]).json()
    s = out["settlement"]
    dim = pay.month_bounds(day.year, day.month)[1].day
    gross = sum(pay.statutory.rupees(v * day.day / dim) for v in COMPS.values())
    e = lines(out)
    assert e[f"Salary {day.strftime('%b %Y')}"] == gross
    y, m, d = ex.service_length(date(2016, 1, 1), day)
    years = y + (1 if m > 6 or (m == 6 and d) else 0)
    assert e["Gratuity"] == 15000 * years
    assert e["Approved claims"] == 900
    if bal > 0:
        assert e["Leave encashment (Earned leave)"] == ex.statutory.rupees(min(bal, 45) * 26000 / 30)
    dd = lines(out, "deductions")
    assert dd["IT recovery"] == 1500 and "Notice period shortfall" not in dd
    assert s["net"] == pytest.approx(s["total_earnings"] - s["total_deductions"])

    r = client.put(f"{A}/cases/{c['id']}/settlement/manual", headers=org["hr"], json={"lines": [
        {"kind": "earning", "label": "Bonus", "amount": 5000}, {"kind": "deduction", "label": "Income tax (TDS)", "amount": 1200}]}).json()
    assert r["settlement"]["net"] == pytest.approx(s["net"] + 3800)

    sub = client.post(f"{A}/cases/{c['id']}/settlement/submit", headers=org["hr"])
    assert sub.status_code == 200, sub.text
    rid = sub.json()["settlement"]["approval_request_id"]
    assert "net" not in str(client.get(f"/api/v1/approvals/{rid}", headers=org["manager"]).json()["payload"])
    assert client.post(f"/api/v1/approvals/{rid}/approve", json={}, headers=org["hr"]).status_code == 403
    approve(client, org, rid, "manager")
    db.expire_all()
    assert db.get(Employee, org["staff"].id).status == "notice"
    approve(client, org, rid, "admin")
    db.expire_all()
    emp = db.get(Employee, org["staff"].id)
    assert emp.status == "exited" and emp.exit_date == day
    assert db.scalar(select(Claim)).status == "paid"
    done = client.get(f"{A}/cases/{c['id']}", headers=org["employee"]).json()
    assert done["status"] == "completed" and done["settlement"]["net"] == r["settlement"]["net"]
    paid = client.post(f"{A}/cases/{c['id']}/settlement/paid", json={"paid_on": day.isoformat(), "payment_reference": "NEFT 123"}, headers=org["hr"])
    assert paid.status_code == 200
    assert client.post(f"{A}/cases/{c['id']}/settlement", headers=org["hr"]).status_code == 400  # closed


def test_submit_guards(client, org):
    c = accepted(client, org)
    u = f"{A}/cases/{c['id']}/settlement"
    assert client.post(f"{u}/submit", headers=org["hr"]).json()["code"] == "bad_status"
    assert client.post(u, headers=org["hr"]).status_code == 200  # an estimate is allowed early
    assert client.post(f"{u}/submit", headers=org["hr"]).json()["code"] == "clearance_pending"
    clear_all(client, org, c)
    assert client.post(f"{u}/submit", headers=org["hr"]).json()["code"] == "before_last_day"


def test_rejected_settlement_returns_to_draft(client, org):
    c = exit_on(client, org, date.today())
    clear_all(client, org, c)
    client.post(f"{A}/cases/{c['id']}/settlement", headers=org["hr"])
    rid = client.post(f"{A}/cases/{c['id']}/settlement/submit", headers=org["hr"]).json()["settlement"]["approval_request_id"]
    assert last_day(client, org, c["id"], date.today()).status_code == 400  # locked while in approval
    client.post(f"/api/v1/approvals/{rid}/reject", json={"comment": "Check the bonus"}, headers=org["manager"])
    out = client.get(f"{A}/cases/{c['id']}", headers=org["hr"]).json()
    assert out["settlement"]["status"] == "draft" and out["status"] == "notice"
    assert client.post(f"{A}/cases/{c['id']}/settlement/submit", headers=org["hr"]).status_code == 200


def test_notice_shortfall_waiver_and_negative_net(client, org):
    c = accepted(client, org)
    out = last_day(client, org, c["id"], date.today()).json()
    assert out["days_short"] == 60
    s = client.post(f"{A}/cases/{c['id']}/settlement", headers=org["hr"]).json()
    assert lines(s, "deductions")["Notice period shortfall"] == 80000  # 40000/30 x 60
    big = client.put(f"{A}/cases/{c['id']}/settlement/manual", headers=org["hr"],
                     json={"lines": [{"kind": "deduction", "label": "Loan", "amount": 900000}]}).json()
    assert big["settlement"]["net"] < 0  # recoverable from the employee
    last_day(client, org, c["id"], date.today(), notice_waived=True)
    s = client.post(f"{A}/cases/{c['id']}/settlement", headers=org["hr"]).json()
    assert "Notice period shortfall" not in lines(s, "deductions")


def test_short_service_has_no_gratuity_but_death_does(client, org, db):
    emp = org["peer_emp"]
    emp.joining_date = date.today() - timedelta(days=800)
    db.commit()
    body = {"employee_id": emp.id, "kind": "death", "resignation_date": date.today().isoformat(), "last_working_day": date.today().isoformat()}
    c = client.post(f"{A}/cases", json=body, headers=org["hr"]).json()
    assert c["status"] == "notice" and c["gratuity_min_waived"]
    assert lines(client.post(f"{A}/cases/{c['id']}/settlement", headers=org["hr"]).json())["Gratuity"] == 30000
    last_day(client, org, c["id"], date.today(), gratuity_min_waived=False)
    assert "Gratuity" not in lines(client.post(f"{A}/cases/{c['id']}/settlement", headers=org["hr"]).json())


def test_lop_after_last_day_is_ignored(client, org, db):
    day = date.today() - timedelta(days=1)
    c = exit_on(client, org, day)
    db.add(AttendanceDay(employee_id=org["staff"].id, day=day, status=DayStatus.PRESENT))
    if date.today().month == day.month:
        db.add(AttendanceDay(employee_id=org["staff"].id, day=date.today(), status=DayStatus.ABSENT))
    db.commit()
    s = client.post(f"{A}/cases/{c['id']}/settlement", headers=org["hr"]).json()["settlement"]
    assert s["calculation"]["months"][0]["lop_days"] == 0


# ---- Payroll interplay ------------------------------------------------------------------------
def _run(db, y, m):
    run = PayrollRun(year=y, month=m)
    db.add(run)
    db.flush()
    pay.compute(db, run)
    db.commit()
    return run


def test_final_month_pay_is_held_and_not_paid_twice(client, org, db):
    day = date.today()
    c = exit_on(client, org, day)
    run = _run(db, day.year, day.month)
    slips = {s.employee_id: s for s in run.payslips}
    assert slips[org["staff"].id].statutory["held_for_fnf"] and not slips[org["peer_emp"].id].statutory.get("held_for_fnf")
    assert run.totals["held"] == slips[org["staff"].id].net_pay
    s = client.post(f"{A}/cases/{c['id']}/settlement", headers=org["hr"]).json()["settlement"]
    assert [(m["year"], m["month"]) for m in s["calculation"]["months"]] == [(day.year, day.month)]
    # A paid (locked, not held) payslip for the final month means nothing is pending.
    slip = slips[org["staff"].id]
    slip.statutory = {k: v for k, v in slip.statutory.items() if k != "held_for_fnf"}
    run.status = "locked"
    db.commit()
    db.expire_all()
    assert ex.pending_months(db, db.get(ExitCase, c["id"])) == []


def test_unpaid_months_since_the_last_payslip(client, org, db):
    c = exit_on(client, org, date.today())
    case = db.get(ExitCase, c["id"])
    first = date.today().replace(day=1)
    two_back = (first - timedelta(days=32)).replace(day=1)
    run = PayrollRun(year=two_back.year, month=two_back.month, status="locked")
    run.payslips.append(Payslip(employee_id=org["staff"].id, days_in_month=30, paid_days=30, earnings={}, deductions={}, gross=1, net_pay=1))
    db.add(run)
    db.commit()
    prev = first - timedelta(days=1)
    assert ex.pending_months(db, case) == [(prev.year, prev.month), (first.year, first.month)]


def test_locking_a_stale_run_is_refused(client, org, db):
    day = date.today()
    run = _run(db, day.year, day.month)  # computed before the exit
    pay.review(db, run, org["users"]["hr"])
    db.commit()
    exit_on(client, org, day)
    db.expire_all()
    with pytest.raises(AppError, match="recompute"):
        pay.lock(db, db.get(PayrollRun, run.id), db.merge(org["users"]["hr"]))


# ---- Clearance and knowledge transfer ---------------------------------------------------------
def test_clearance_rules_and_assignment(client, org):
    c = accepted(client, org)
    by = {x["department"]: x for x in c["clearances"]}
    it, mgr = f"{A}/clearances/{by['it']['id']}", f"{A}/clearances/{by['manager']['id']}"
    assert client.patch(it, json={"cleared": True}, headers=org["hr"]).json()["code"] == "items_open"
    assert client.patch(it, json={"remarks": "x"}, headers=org["manager"]).status_code == 404  # managers only clear "manager"
    assert client.patch(mgr, json={"remarks": "ok"}, headers=org["manager"]).status_code == 200
    assert client.patch(mgr, json={"remarks": "ok"}, headers=org["other_mgr"]).status_code == 404
    assert client.patch(mgr, json={"remarks": "ok"}, headers=org["employee"]).status_code == 404  # never your own
    # Assign IT to a colleague, who then sees and completes just that clearance.
    assert client.patch(it, json={"assignee_id": org["users"]["employee"].id}, headers=org["hr"]).json()["code"] == "bad_assignee"
    assert client.patch(it, json={"assignee_id": org["users"]["peer"].id}, headers=org["hr"]).status_code == 200
    mine = client.get(f"{A}/clearances/mine", headers=org["peer"]).json()["items"]
    assert [m["department"] for m in mine] == ["it"]
    assert client.get(f"{A}/cases/{c['id']}", headers=org["peer"]).status_code == 404
    done = client.patch(it, json={"items": [{"text": "Laptop", "done": True}], "recovery_amount": 500, "cleared": True}, headers=org["peer"]).json()
    assert done["status"] == "cleared" and done["cleared_by"]
    assert client.patch(it, json={"items": [{"text": "Laptop", "done": False}]}, headers=org["peer"]).json()["code"] == "cleared"
    assert client.patch(it, json={"cleared": False}, headers=org["peer"]).json()["status"] == "in_progress"
    assert client.patch(it, json={"assignee_id": None}, headers=org["peer"]).status_code in (403, 404)
    # The recovery amount is hidden from the leaver.
    own = client.get(f"{A}/cases/{c['id']}", headers=org["employee"]).json()
    assert all(x["recovery_amount"] is None for x in own["clearances"])
    seen = client.get(f"{A}/cases/{c['id']}", headers=org["manager"]).json()
    assert seen["settlement"] is None and "With a recovery" in [e["text"] for e in seen["events"]]  # no amount in the timeline either


def test_knowledge_transfer_and_documents(client, org):
    c = accepted(client, org)
    r = client.post(f"{A}/cases/{c['id']}/kt", json={"title": "Runbook", "recipient_id": org["peer_emp"].id}, headers=org["employee"])
    item = r.json()["kt_items"][0]
    assert client.post(f"{A}/cases/{c['id']}/kt", json={"title": "x", "recipient_id": org["staff"].id}, headers=org["employee"]).status_code == 400
    assert client.post(f"{A}/cases/{c['id']}/kt", json={"title": "x"}, headers=org["other_mgr"]).status_code == 404
    up = client.post(f"{A}/kt/{item['id']}/documents", files={"file": ("notes.pdf", io.BytesIO(PDF), "application/pdf")}, headers=org["employee"])
    assert up.status_code == 201, up.text
    doc = up.json()["documents"][0]
    assert client.get(f"{A}/kt/mine", headers=org["peer"]).json()[0]["title"] == "Runbook"
    assert client.get(f"{A}/kt/documents/{doc['id']}/download", headers=org["peer"]).status_code == 200  # recipient
    assert client.get(f"{A}/kt/documents/{doc['id']}/download", headers=org["other_mgr"]).status_code == 404
    assert client.put(f"{A}/kt/{item['id']}", json={"title": "Runbook", "status": "done"}, headers=org["peer"]).status_code == 404
    assert client.put(f"{A}/kt/{item['id']}", json={"title": "Runbook", "status": "done"}, headers=org["manager"]).json()["status"] == "done"
    assert client.delete(f"{A}/kt/{item['id']}", headers=org["employee"]).status_code == 200


# ---- Exit interview (7.11) --------------------------------------------------------------------
def test_exit_interview_is_private_to_hr(client, org, db):
    c = accepted(client, org)
    u = f"{A}/cases/{c['id']}/interview"
    body = {"primary_reason": "career_growth", "reasons": ["better_pay"], "ratings": {"manager": 2}, "would_recommend": True, "comments": "SECRET-ANSWER"}
    assert client.put(u, json=body, headers=org["manager"]).status_code == 403
    assert client.put(u, json={**body, "ratings": {"manager": 9}}, headers=org["employee"]).status_code == 400
    assert client.put(u, json={**body, "primary_reason": "nope"}, headers=org["employee"]).status_code == 400
    saved = client.put(u, json=body, headers=org["employee"])
    assert saved.status_code == 200 and "SECRET-ANSWER" not in saved.text
    assert client.put(u, json=body, headers=org["employee"]).status_code == 400  # once
    for who in ("manager", "employee", "ceo"):
        assert client.get(u, headers=org[who]).status_code == 403
        assert client.get(f"{A}/interviews/summary", headers=org[who]).status_code == 403
        assert "SECRET-ANSWER" not in client.get(f"{A}/cases/{c['id']}", headers=org[who]).text
    for who in ("hr", "admin"):
        assert client.get(u, headers=org[who]).json()["comments"] == "SECRET-ANSWER"
    assert client.get(f"{A}/interviews/summary", headers=org["hr"]).json()["reasons"] == [{"label": "Career growth", "count": 1}]
    row = db.scalar(select(ExitInterview))
    assert row.tenure_months > 100 and row.manager_id == org["boss"].id  # snapshot for the attrition model
    audit = client.get("/api/v1/audit-logs", headers=org["admin"])
    if audit.status_code == 200:
        assert "SECRET-ANSWER" not in audit.text


# ---- Letters (7.10) ---------------------------------------------------------------------------
def test_letters_need_settlement_and_land_in_documents(client, org, db):
    c = exit_on(client, org, date.today())
    u = f"{A}/cases/{c['id']}/letters/relieving"
    draft = client.get(f"{u}/draft", headers=org["hr"]).json()["body"]
    assert "Asha" in draft and "{" not in draft
    assert client.post(u, json={"body": draft}, headers=org["hr"]).json()["code"] == "not_settled"
    clear_all(client, org, c)
    client.post(f"{A}/cases/{c['id']}/settlement", headers=org["hr"])
    rid = client.post(f"{A}/cases/{c['id']}/settlement/submit", headers=org["hr"]).json()["settlement"]["approval_request_id"]
    approve(client, org, rid, "manager", "admin")
    assert client.put(f"{A}/letter-templates/relieving", json={"body": "Dear {employee_name}, you are relieved on {last_working_day}."}, headers=org["hr"]).status_code == 200
    assert "Dear Asha Patel" in client.get(f"{u}/draft", headers=org["hr"]).json()["body"]
    for _ in range(2):  # regenerating replaces the document
        assert client.post(u, json={"body": draft + "\nRegards ₹ – ok"}, headers=org["hr"]).status_code == 201
    docs = db.scalars(select(EmployeeDocument).where(EmployeeDocument.employee_id == org["staff"].id)).all()
    assert [d.category for d in docs] == ["relieving_letter"]
    pdf = client.get(f"{u}/download", headers=org["employee"])
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert client.get(f"{u}/download", headers=org["manager"]).status_code == 404
    assert client.get(f"{A}/cases/{c['id']}/letters/bogus/draft", headers=org["hr"]).status_code == 404


# ---- Contractors and labour law ---------------------------------------------------------------
def test_contractor_expiry_alerts_once_at_30_days(client, org, db):
    con = client.post(f"{A}/contractors", json={"name": "Guard Co"}, headers=org["hr"]).json()
    assert client.post(f"{A}/contractors", json={"name": "guard co"}, headers=org["hr"]).status_code == 400
    today = date.today()

    def add(days, name="lic.pdf"):
        data = {"doc_type": "labour_licence", "expiry_date": (today + timedelta(days=days)).isoformat()}
        return client.post(f"{A}/contractors/{con['id']}/documents", data=data, files={"file": (name, io.BytesIO(PDF), "application/pdf")}, headers=org["hr"])

    assert add(31).status_code == 201
    assert db.scalar(select(Notification).where(Notification.title.like("Contractor document%"))) is None
    out = add(30).json()
    assert out["expiring"] == 1
    first = db.scalars(select(Notification).where(Notification.title.like("Contractor document%"))).all()
    assert {n.user_id for n in first} == {org["users"]["hr"].id, org["users"]["hr2"].id}
    assert client.post(f"{A}/contractors/check-expiry", headers=org["hr"]).json()["sent"] == 0  # only once
    assert ex.check_contractor_expiry(db, today + timedelta(days=1)) == 1  # the 31-day one reaches 30 days
    db.commit()
    doc = db.scalar(select(ContractorDocument).where(ContractorDocument.expiry_date == today + timedelta(days=30)))
    doc.expiry_date = today + timedelta(days=10)  # renewed dates alert again
    db.commit()
    assert ex.check_contractor_expiry(db) == 1
    bad = client.post(f"{A}/contractors/{con['id']}/documents", data={"doc_type": "labour_licence"}, files={"file": ("x.pdf", io.BytesIO(b"MZ"), "application/pdf")},
                      headers=org["hr"])
    assert bad.status_code == 400


def test_labour_law_tracking(client, org):
    body = {"title": "PF ceiling", "category": "pf", "effective_from": (date.today() + timedelta(days=10)).isoformat(), "new_rate": "25,000"}
    law = client.post(f"{A}/labour-laws", json=body, headers=org["hr"]).json()
    assert law["in_effect"] is False
    assert client.put(f"{A}/labour-laws/{law['id']}", json={**body, "effective_from": date.today().isoformat()}, headers=org["hr"]).json()["in_effect"]
    assert client.post(f"{A}/labour-laws", json={**body, "reference_url": "javascript:alert(1)"}, headers=org["hr"]).status_code == 422


def test_exit_policy_is_validated_and_used(client, org):
    pol = client.get("/api/v1/settings/exit-policy", headers=org["hr"]).json()["policy"]
    changed = copy.deepcopy(pol)
    changed["notice_by_designation"] = {"SE": 30}
    changed["gratuity"]["cap"] = 100000
    assert client.put("/api/v1/settings/exit-policy", json=changed, headers=org["hr"]).status_code == 200
    assert client.get(f"{A}/preview", headers=org["employee"]).json()["notice_days"] == 30
    bad = copy.deepcopy(pol)
    bad["gratuity"]["month_days"] = 0
    assert client.put("/api/v1/settings/exit-policy", json=bad, headers=org["hr"]).status_code == 422
    bad = copy.deepcopy(pol)
    bad["encashment"]["wage_components"] = []
    assert client.put("/api/v1/settings/exit-policy", json=bad, headers=org["hr"]).status_code in (400, 422)
    assert client.put("/api/v1/settings/exit-policy", json=pol, headers=org["manager"]).status_code == 403


# ---- Permissions ------------------------------------------------------------------------------
def test_scope_and_amount_visibility(client, org):
    c = exit_on(client, org, date.today())
    client.post(f"{A}/cases/{c['id']}/settlement", headers=org["hr"])
    u = f"{A}/cases/{c['id']}"
    assert client.get(u, headers=org["manager"]).json()["settlement"] is None  # managers never see amounts
    assert client.get(u, headers=org["employee"]).json()["settlement"] is None  # not before approval
    assert client.get(u, headers=org["peer"]).status_code == 404
    assert client.get(u, headers=org["other_mgr"]).status_code == 404
    assert [x["id"] for x in client.get(f"{A}/cases", headers=org["manager"]).json()["items"]] == [c["id"]]
    assert client.get(f"{A}/cases", headers=org["peer"]).json()["items"] == []


def test_hr_only_endpoints(client, org):
    c = accepted(client, org)
    u = f"{A}/cases/{c['id']}"
    today = date.today().isoformat()
    calls = [("post", f"{A}/cases", {"employee_id": org["peer_emp"].id, "kind": "termination", "resignation_date": today, "last_working_day": today}),
             ("patch", f"{u}/last-day", {"last_working_day": today}), ("post", f"{u}/settlement", None), ("post", f"{u}/settlement/submit", None),
             ("put", f"{u}/settlement/manual", {"lines": []}), ("get", f"{A}/letter-templates", None), ("get", f"{u}/letters/relieving/draft", None),
             ("get", f"{A}/contractors", None), ("post", f"{A}/contractors", {"name": "X"}), ("get", f"{A}/labour-laws", None),
             ("get", "/api/v1/settings/exit-policy", None), ("get", f"{A}/assignees", None)]
    for method, url, body in calls:
        for who in ("employee", "manager"):
            r = client.request(method, url, json=body, headers=org[who])
            assert r.status_code == 403, (who, method, url, r.status_code)
        assert client.request(method, url, json=body).status_code == 401


def test_hr_cannot_manage_their_own_exit(client, org, db):
    emp = make_employee(db, first_name="Hina", manager=org["boss"], salary_structure=SALARY)
    u = make_user(db, Role.HR, employee=emp)
    h = login(client, u.email)
    c = client.post(f"{A}/resign", json={}, headers=h).json()
    approve(client, org, c["approval_request_id"], "manager", "ceo", "hr")
    assert client.post(f"{A}/cases/{c['id']}/settlement", headers=h).status_code == 403
    assert last_day_status(client, h, c["id"]) == 403
    assert client.get(f"{A}/clearances/mine", headers=h).json()["items"] == []


def last_day_status(client, h, cid):
    return client.patch(f"{A}/cases/{cid}/last-day", json={"last_working_day": date.today().isoformat()}, headers=h).status_code
