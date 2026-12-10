"""Attendance, leave, claims, payroll and statutory (PF / ESIC / PT) calculations, workflows and permissions."""
from __future__ import annotations

import io
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.core.permissions import Role
from app.models import (
    AttendanceDay, AuditLog, Claim, Holiday, LeaveBalance, LeaveRequest, LeaveType, OvertimeEntry, PayProfile, Punch, Shift,
    StatutorySetting,
)
from app.services.payroll import attendance, claims, leave, statutory
from app.services.payroll import payroll as pay
from tests.conftest import login, make_employee, make_user

A, L, P, C, CO = "/api/v1/attendance", "/api/v1/leave", "/api/v1/payroll", "/api/v1/claims", "/api/v1/compliance"
PF, ESIC, PT = (statutory.DEFAULTS[k] for k in ("pf", "esic", "pt"))
CLAIMS = statutory.DEFAULTS["claims"]


def last_month() -> tuple[int, int]:
    d = date.today().replace(day=1) - timedelta(days=1)
    return d.year, d.month


def salary(basic, hra=0, special=0, other=0):
    return {"ctc_annual": (basic + hra + special + other) * 12, "basic": basic, "hra": hra, "special_allowance": special, "other_allowances": other}


@pytest.fixture
def org(db, client):
    manager_emp = make_employee(db, first_name="Vikram", last_name="Mehta", salary_structure=salary(60000, 30000, 20000))
    staff = make_employee(db, manager=manager_emp, first_name="Asha", last_name="Patel", joining_date=date(2020, 1, 1),
                          salary_structure=salary(20000, 10000, 8000, 2000))
    other = make_employee(db, first_name="Other", last_name="Person", salary_structure=salary(15000, 3000))
    hr = make_user(db, Role.HR)
    manager = make_user(db, Role.MANAGER, employee=manager_emp)
    employee = make_user(db, Role.EMPLOYEE, employee=staff)
    other_user = make_user(db, Role.EMPLOYEE, employee=other)
    admin = make_user(db, Role.ADMIN)
    return {"hr": login(client, hr.email), "manager": login(client, manager.email), "employee": login(client, employee.email),
            "other": login(client, other_user.email), "admin": login(client, admin.email),
            "staff": staff, "manager_emp": manager_emp, "other_emp": other, "employee_user": employee, "manager_user": manager}


# ---- PF ---------------------------------------------------------------------------------------
def test_pf_below_ceiling():
    r = statutory.pf(12000, PF)
    assert r["employee"] == 1440 and r["eps"] == 1000 and r["epf_diff"] == 440 and r["edli"] == 60 and r["admin"] == 60


def test_pf_capped_at_ceiling_and_eps_always_capped():
    r = statutory.pf(40000, PF)
    assert r["epf_wages"] == 15000 and r["employee"] == 1800 and r["eps"] == 1250 and r["epf_diff"] == 550
    full = statutory.pf(40000, {**PF, "restrict_to_ceiling": False})
    assert full["employee"] == 4800 and full["eps"] == 1250 and full["epf_diff"] == 4800 - 1250


def test_pf_rounding_opt_out_and_zero():
    assert statutory.pf(10001, PF)["employee"] == 1200  # 1200.12 -> 1200
    assert statutory.pf(10005, PF)["employee"] == 1201  # 1200.6 -> 1201 (half up)
    assert statutory.pf(20000, PF, applicable=False)["employee"] == 0
    assert statutory.pf(0, PF)["employee"] == 0


# ---- ESIC --------------------------------------------------------------------------------------
def test_esic_threshold_is_inclusive_and_rounds_up():
    assert statutory.esic_eligible(21000, ESIC) and not statutory.esic_eligible(21001, ESIC) and not statutory.esic_eligible(0, ESIC)
    r = statutory.esic(18001, ESIC, eligible=True)
    assert r["employee"] == 136 and r["employer"] == 586  # 135.0075 -> 136, 585.0325 -> 586
    assert statutory.esic(20000, ESIC, eligible=False) == {"esic_wages": 0, "employee": 0, "employer": 0}


# ---- Professional Tax -----------------------------------------------------------------------------
@pytest.mark.parametrize("state,gross,month,expected", [
    ("Gujarat", 11999, 5, 0), ("Gujarat", 12000, 5, 0), ("Gujarat", 12001, 5, 200), ("Gujarat", 80000, 2, 200),
    ("Maharashtra", 7500, 5, 0), ("Maharashtra", 9000, 5, 175), ("Maharashtra", 25000, 5, 200), ("Maharashtra", 25000, 2, 300),
    ("Karnataka", 24999, 5, 0), ("Karnataka", 25000, 5, 200), ("Gujarat", 0, 5, 0),
])
def test_professional_tax_slabs(state, gross, month, expected):
    assert statutory.professional_tax(gross, PT, state, month) == expected


def test_pt_state_defaults_to_gujarat():
    assert statutory.pt_state(PT, None) == "Gujarat" and statutory.pt_state(PT, "Kerala") == "Gujarat"
    assert statutory.pt_state(PT, "maharashtra") == "Maharashtra"


def test_settings_are_versioned_by_effective_date(db):
    db.add(StatutorySetting(kind="esic", effective_from=date(2027, 1, 1), config={**ESIC, "wage_threshold": 25000}))
    db.commit()
    assert statutory.get(db, "esic", date(2026, 12, 31))["wage_threshold"] == 21000
    assert statutory.get(db, "esic", date(2027, 1, 31))["wage_threshold"] == 25000
    with pytest.raises(AppError, match="No ESIC settings are effective"):
        statutory.get(db, "esic", date(2000, 1, 1))  # nothing effective -> clear error, never a hardcoded fallback


def test_settings_validation():
    with pytest.raises(AppError):
        statutory.validate("pf", {**PF, "eps_rate": 13})
    with pytest.raises(AppError):
        statutory.validate("pt", {"default_state": "Goa", "states": PT["states"]})
    with pytest.raises(AppError):
        statutory.validate("pt", {"default_state": "Gujarat", "states": {"Gujarat": {"slabs": [{"above": 0, "amount": 3000}]}}})


# ---- Attendance ---------------------------------------------------------------------------------
def general():
    return Shift(id=1, name="G", code="G", start_time=time(9, 30), end_time=time(18, 30), grace_minutes=10, half_day_minutes=240, weekly_offs=[6])


def at(d, h, m):
    return datetime.combine(d, time(h, m))


MON = date(2026, 11, 2)  # a Monday


def test_attendance_rules():
    s = general()
    ok = attendance.evaluate_day(s, MON, [at(MON, 9, 35), at(MON, 18, 40)], holiday=None, leave=None)
    assert ok["status"] == "present" and ok["flags"] == [] and ok["worked_minutes"] == 545
    late = attendance.evaluate_day(s, MON, [at(MON, 9, 45), at(MON, 18, 40)], holiday=None, leave=None)
    assert "late" in late["flags"] and late["late_minutes"] == 15
    one = attendance.evaluate_day(s, MON, [at(MON, 9, 30)], holiday=None, leave=None)
    assert "missing_punch" in one["flags"]
    half = attendance.evaluate_day(s, MON, [at(MON, 9, 30), at(MON, 12, 30)], holiday=None, leave=None)
    assert half["status"] == "half_day" and "early_exit" in half["flags"]
    absent = attendance.evaluate_day(s, MON, [], holiday=None, leave=None)
    assert absent["status"] == "absent" and absent["flags"] == ["absent"]
    sunday = MON + timedelta(days=6)
    assert attendance.evaluate_day(s, sunday, [], holiday=None, leave=None)["status"] == "weekly_off"
    assert attendance.evaluate_day(s, MON, [], holiday="Diwali", leave=None)["status"] == "holiday"
    ot = attendance.evaluate_day(s, MON, [at(MON, 9, 30), at(MON, 20, 0)], holiday=None, leave=None)
    assert ot["ot_minutes"] == 90
    worked_sunday = attendance.evaluate_day(s, sunday, [at(sunday, 10, 0), at(sunday, 14, 0)], holiday=None, leave=None)
    assert worked_sunday["status"] == "present" and worked_sunday["ot_minutes"] == 240 and "late" not in worked_sunday["flags"]


def night():
    return Shift(id=2, name="N", code="N", start_time=time(22, 0), end_time=time(6, 0), grace_minutes=10, half_day_minutes=240, weekly_offs=[6])


def early():
    return Shift(id=3, name="E", code="E", start_time=time(6, 0), end_time=time(14, 0), grace_minutes=10, half_day_minutes=240, weekly_offs=[6])


def test_night_shift_rules():
    s, tue = night(), MON + timedelta(days=1)
    ok = attendance.evaluate_day(s, MON, [at(MON, 22, 5), at(tue, 6, 2)], holiday=None, leave=None)
    assert (ok["status"], ok["worked_minutes"], ok["flags"], ok["ot_minutes"]) == ("present", 477, [], 0)
    late = attendance.evaluate_day(s, MON, [at(tue, 0, 15), at(tue, 6, 0)], holiday=None, leave=None)
    assert late["late_minutes"] == 135 and "late" in late["flags"]  # arrived after midnight
    left_early = attendance.evaluate_day(s, MON, [at(MON, 22, 0), at(tue, 3, 0)], holiday=None, leave=None)
    assert "early_exit" in left_early["flags"]
    assert attendance.evaluate_day(s, MON, [at(MON, 22, 0), at(tue, 8, 0)], holiday=None, leave=None)["ot_minutes"] == 120


def test_punches_belong_to_the_nearest_shift():
    shifts = {"night": night(), "general": general(), "early": early()}
    tue, wed = MON + timedelta(days=1), MON + timedelta(days=2)

    def rota(plan: dict):  # day -> shift name; other days: general
        return attendance.PunchDays(lambda _emp, d: shifts[plan.get(d, "general")])

    nights = rota({MON: "night", tue: "night", wed: "night"})
    assert nights(1, at(tue, 6, 2)) == MON and nights(1, at(tue, 21, 55)) == tue
    days = rota({})
    assert days(1, at(tue, 0, 40)) == MON and days(1, at(tue, 9, 25)) == tue  # stayed late; the next morning
    doubles = rota({MON: "early", tue: "early"})
    assert doubles(1, at(MON, 22, 30)) == MON  # stayed for a second shift
    switch = rota({MON: "night", tue: "general"})
    assert switch(1, at(tue, 6, 5)) == MON and switch(1, at(tue, 9, 20)) == tue  # from nights to days


def test_biometric_import_maps_columns_dedupes_and_processes(client, db, org):
    staff = org["staff"]
    db.add(PayProfile(employee_id=staff.id, biometric_id="77"))
    db.commit()
    day = date.today() - timedelta(days=3)
    csv = f"UserID,Punch Time\n77,{day:%d/%m/%Y} 09:31\n77,{day:%d/%m/%Y} 18:35\n77,{day:%d/%m/%Y} 18:35\n999,{day:%d/%m/%Y} 09:00\n"
    prev = client.post(f"{A}/import/preview", headers=org["hr"], files={"file": ("punches.csv", csv.encode())}).json()
    assert prev["suggested"]["id_column"] == "UserID" and prev["suggested"]["id_type"] == "biometric_id"
    assert prev["suggested"]["datetime_column"] == "Punch Time"
    import json

    out = client.post(f"{A}/import", headers=org["hr"], files={"file": ("punches.csv", csv.encode())},
                      data={"mapping": json.dumps(prev["suggested"])}).json()
    assert out["created"] == 2 and out["duplicates"] == 1 and out["unknown_ids"] == ["999"]
    row = db.scalar(select(AttendanceDay).where(AttendanceDay.employee_id == staff.id, AttendanceDay.day == day))
    if day.weekday() != 6:
        assert row.status == "present" and row.worked_minutes == 544


def test_xlsx_import_with_separate_date_and_time(db, org):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Emp Code", "Date", "Time"])
    d = date.today() - timedelta(days=2)
    ws.append([org["staff"].employee_code, d.strftime("%Y-%m-%d"), "09:40"])
    buf = io.BytesIO()
    wb.save(buf)
    headers, rows = attendance.read_table("p.xlsx", buf.getvalue())
    m = attendance.suggest_mapping(headers)
    assert m["id_type"] == "employee_code" and m["date_column"] == "Date" and m["time_column"] == "Time"
    assert attendance.import_punches(db, headers, rows, m)["created"] == 1
    assert db.scalar(select(Punch).where(Punch.employee_id == org["staff"].id)).punched_at.hour == 9


def test_anomaly_detection_flags_the_odd_one_out(db):
    emps = [make_employee(db) for _ in range(12)]
    start = MON - timedelta(days=28)
    for i, e in enumerate(emps):
        for k in range(20):
            d = start + timedelta(days=k)
            if d.weekday() == 6:
                continue
            if i == 0 and k % 3 == 0:
                db.add(AttendanceDay(employee_id=e.id, day=d, status="absent", flags=["absent"]))
            else:
                late = (110 + k % 20) if i == 0 else (k * 7 + i * 3) % 9
                db.add(AttendanceDay(employee_id=e.id, day=d, status="present", first_in=time(9, 25 + late % 30) if late < 30 else time(11, late % 60),
                                     worked_minutes=540 if i else 420, flags=["late"] if late > 10 else []))
    db.commit()
    out = attendance.anomalies(db, start, start + timedelta(days=20))
    assert out["analysed"] == 12 and out["items"] and out["items"][0]["employee"]["id"] == emps[0].id
    assert out["items"][0]["reasons"]
    assert attendance.anomalies(db, start, start + timedelta(days=20), {emps[0].id})["note"]  # too few employees


# ---- Leave ---------------------------------------------------------------------------------------------
def lt(db, code):
    return db.scalar(select(LeaveType).where(LeaveType.code == code))


def test_leave_accrual_and_working_days(db, org):
    el, cl = lt(db, "EL"), lt(db, "CL")
    assert leave.accrued(el, 2026, date(2026, 4, 15)) == 6.0  # 18/12 x 4 months
    assert leave.accrued(el, 2025, date(2026, 4, 15)) == 18 and leave.accrued(el, 2027, date(2026, 4, 15)) == 0
    assert leave.accrued(cl, 2026, date(2026, 1, 2)) == 8
    assert leave.accrued(lt(db, "LOP"), 2026, date(2026, 6, 1)) == 0
    db.add(Holiday(day=MON + timedelta(days=2), name="Test holiday"))
    db.commit()
    assert leave.working_days(db, org["staff"].id, MON, MON + timedelta(days=6)) == 5  # Mon-Sun minus Sunday and the holiday
    assert leave.working_days(db, org["staff"].id, MON, MON, half_day=True) == 0.5


def future_monday(weeks=2):
    """A Monday a few weeks ahead with at least three working weeks left in its year (December -> next February)."""
    d = date.today() + timedelta(days=7 * weeks)
    if d.month == 12 or (d.month == 11 and d.day > 20):
        d = date(d.year + (d.month == 12), 2, 2)
    return d - timedelta(days=d.weekday())


def test_leave_application_approval_updates_balance_and_attendance(client, db, org):
    cl = lt(db, "CL")
    start = future_monday()
    res = client.post(f"{L}/requests", headers=org["employee"], json={"leave_type_id": cl.id, "start_date": start.isoformat(),
                                                                      "end_date": (start + timedelta(days=1)).isoformat(), "reason": "Family function"})
    assert res.status_code == 201, res.text
    req = res.json()
    assert req["days"] == 2 and req["status"] == "pending"
    bal = {b["leave_type"]["code"]: b for b in client.get(f"{L}/balances", headers=org["employee"], params={"year": start.year}).json()["balances"]}
    assert bal["CL"]["pending"] == 2 and bal["CL"]["available"] == 6
    # overlapping request refused; manager approves through Approvals
    assert client.post(f"{L}/requests", headers=org["employee"], json={"leave_type_id": cl.id, "start_date": start.isoformat(),
                                                                       "end_date": start.isoformat()}).status_code == 409
    assert client.post(f"/api/v1/approvals/{req['approval_request_id']}/approve", headers=org["manager"], json={}).status_code == 200
    db.expire_all()
    r = db.get(LeaveRequest, req["id"])
    assert r.status == "approved"
    assert db.scalar(select(LeaveBalance).where(LeaveBalance.employee_id == org["staff"].id, LeaveBalance.leave_type_id == cl.id)).used == 2
    assert db.scalar(select(AttendanceDay).where(AttendanceDay.employee_id == org["staff"].id, AttendanceDay.day == start)).status == "leave"
    # cancelling future approved leave restores the balance
    client.post(f"{L}/requests/{req['id']}/cancel", headers=org["employee"])
    bal = {b["leave_type"]["code"]: b for b in client.get(f"{L}/balances", headers=org["employee"], params={"year": start.year}).json()["balances"]}
    assert bal["CL"]["used"] == 0 and bal["CL"]["available"] == 8


def test_leave_validation_edge_cases(client, db, org):
    cl, lop = lt(db, "CL"), lt(db, "LOP")
    start = future_monday(3)
    post = lambda **kw: client.post(f"{L}/requests", headers=org["employee"], json={"leave_type_id": cl.id, "start_date": start.isoformat(),  # noqa: E731
                                                                                    "end_date": start.isoformat(), **kw})
    assert post(end_date=(start - timedelta(days=1)).isoformat()).status_code == 400  # end before start
    assert post(end_date=(start + timedelta(days=1)).isoformat(), half_day=True).status_code == 400  # half day spans 2 days
    assert post(start_date=(start + timedelta(days=6)).isoformat(), end_date=(start + timedelta(days=6)).isoformat()).status_code == 400  # a Sunday
    too_long = post(end_date=(start + timedelta(days=13)).isoformat())
    assert too_long.status_code == 400 and "Not enough" in too_long.json()["detail"]
    lop_res = client.post(f"{L}/requests", headers=org["employee"], json={"leave_type_id": lop.id, "start_date": start.isoformat(),
                                                                          "end_date": (start + timedelta(days=13)).isoformat()})
    assert lop_res.status_code == 201  # unpaid leave has no balance limit
    assert post(start_date=f"{start.year}-12-30", end_date=f"{start.year + 1}-01-02").status_code == 400  # across years


def test_approval_hooks_ignore_forged_or_free_form_requests(client, db, org):
    """Free-form requests can't pose as a leave, claim, offer ...; only the request made by the leave form may change a leave."""
    cl = lt(db, "CL")
    real = LeaveRequest(employee_id=org["staff"].id, leave_type_id=cl.id, start_date=MON, end_date=MON, days=1, status="pending")
    db.add(real)
    db.commit()
    def submit(entity_type, entity_id, title="Leave note"):
        return client.post("/api/v1/approvals", headers=org["employee"], json={"workflow_code": "leave_request", "entity_type": entity_type,
                                                                               "entity_id": entity_id, "title": title})
    for entity_type in ("leave", "claim", "offer", "exit", "fnf", "increment", "job"):  # kinds that belong to a module
        res = submit(entity_type, str(real.id))
        assert (res.status_code, res.json()["code"]) == (400, "reserved_type"), res.text
    res = submit("manual_request", "1")
    assert res.status_code == 201, res.text
    assert client.post(f"/api/v1/approvals/{res.json()['id']}/approve", headers=org["manager"], json={}).status_code == 200
    db.expire_all()
    assert db.get(LeaveRequest, real.id).status == "pending"


# ---- Claims ----------------------------------------------------------------------------------------------
def test_bill_amount_and_date_are_read():
    text = "SUPER PHARMACY\nInvoice 2026/45\nDate: 12/11/2026\nParacetamol 2 x 45.00\nGrand Total: Rs. 1,234.50\nThank you"
    assert claims.read_amount(text) == 1234.5
    assert claims.read_amount("Invoice 2026\nTotal ₹ 899") == 899
    assert claims.read_amount("nothing here") is None


def test_reimbursement_policy_limit_and_mismatch(db, org):
    cfg = CLAIMS
    bd = date.today() - timedelta(days=3)
    first = claims.reimbursement_check(db, org["staff"].id, "medical", bd, 1000, cfg)
    assert first["eligible"] == 1000 and not first["flags"]
    db.add(Claim(employee_id=org["staff"].id, kind="reimbursement", category="medical", bill_date=bd, amount_claimed=1000,
                 amount_eligible=1000, status="approved", amount_approved=1000))
    db.commit()
    second = claims.reimbursement_check(db, org["staff"].id, "medical", bd, 600, cfg, {"amount": 650.0, "date": None, "method": "pdf_text"})
    assert second["eligible"] == 250 and "over_limit" in second["flags"] and "amount_mismatch" in second["flags"]
    old = claims.reimbursement_check(db, org["staff"].id, "internet", date.today() - timedelta(days=120), 500, cfg)
    assert "old_bill" in old["flags"]
    with pytest.raises(AppError):
        claims.reimbursement_check(db, org["staff"].id, "medical", date.today() + timedelta(days=1), 100, cfg)


def test_travel_ta_da_calculation():
    end = date.today() - timedelta(days=1)
    t = {"from_date": end - timedelta(days=2), "to_date": end, "city_tier": "A", "mode": "air", "fare": 18000, "lodging": 10000}
    r = claims.travel_calc(t, CLAIMS)
    assert r["days"] == 3 and r["nights"] == 2 and r["ta"] == 15000 and r["da"] == 4500 and r["lodging"] == 8000
    assert r["eligible"] == 27500 and r["claimed"] == 32500 and "capped" in r["flags"]
    same_day = claims.travel_calc({"from_date": end, "to_date": end, "city_tier": "C", "mode": "own_bike", "distance_km": 80}, CLAIMS)
    assert same_day["ta"] == 400 and same_day["da"] == 375 and same_day["lodging"] == 0 and same_day["eligible"] == 775
    with pytest.raises(AppError):
        claims.travel_calc({**t, "mode": "own_car", "distance_km": 0}, CLAIMS)
    with pytest.raises(AppError):
        claims.travel_calc({**t, "to_date": date.today() + timedelta(days=2)}, CLAIMS)


def _pdf(lines):
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for line in lines:
        pdf.cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def test_reimbursement_workflow_ocr_and_payroll(client, db, org):
    bd = date.today() - timedelta(days=5)
    bill = _pdf(["CITY BROADBAND", f"Bill date: {bd:%d/%m/%Y}", "Total amount: Rs. 999.00"])
    res = client.post(f"{C}/reimbursement", headers=org["employee"], files={"file": ("bill.pdf", bill)},
                      data={"category": "internet", "amount": "999", "bill_date": bd.isoformat(), "description": "Home broadband"})
    assert res.status_code == 201, res.text
    c = res.json()
    assert c["ocr"]["amount"] == 999 and c["ocr"]["date"] == bd.isoformat() and c["amount_eligible"] == 999 and c["status"] == "pending"
    ar = c["approval_request_id"]
    assert client.post(f"/api/v1/approvals/{ar}/approve", headers=org["manager"], json={}).status_code == 200
    assert client.post(f"/api/v1/approvals/{ar}/approve", headers=org["hr"], json={}).status_code == 200
    db.expire_all()
    claim = db.get(Claim, c["id"])
    assert claim.status == "approved" and claim.amount_approved == 999
    assert client.post(f"{C}/reimbursement", headers=org["employee"], data={"category": "internet", "amount": "10",
                                                                            "bill_date": bd.isoformat()}).status_code == 400  # bill required


def test_travel_claim_submission(client, org):
    end = date.today() - timedelta(days=1)
    prev = client.post(f"{C}/travel/preview", headers=org["employee"], json={"destination": "Pune", "from_date": end.isoformat(),
                                                                             "to_date": end.isoformat(), "city_tier": "B", "mode": "own_car", "distance_km": 150}).json()
    assert prev["ta"] == 1800 and prev["da"] == 500
    res = client.post(f"{C}/travel", headers=org["employee"], data={"destination": "Pune", "from_date": end.isoformat(), "to_date": end.isoformat(),
                                                                    "city_tier": "B", "mode": "own_car", "distance_km": "150"})
    assert res.status_code == 201 and res.json()["amount_eligible"] == 2300 and res.json()["approval_request_id"]


def test_managers_apply_for_their_own_leave_and_claims(client, db, org):
    day = future_monday().isoformat()
    body = {"leave_type_id": lt(db, "CL").id, "start_date": day, "end_date": day}
    assert client.post(f"{L}/requests/preview", headers=org["manager"], json=body).status_code == 200
    res = client.post(f"{L}/requests", headers=org["manager"], json={**body, "reason": "Personal work"})
    assert res.status_code == 201, res.text
    request = res.json()["approval_request_id"]
    assert client.post(f"/api/v1/approvals/{request}/approve", headers=org["manager"], json={}).status_code == 403  # never one's own
    assert client.post(f"/api/v1/approvals/{request}/approve", headers=org["hr"], json={}).status_code == 200  # no manager above: HR decides
    db.expire_all()
    assert db.get(LeaveRequest, res.json()["id"]).status == "approved"
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    trip = {"destination": "Pune", "from_date": yesterday, "to_date": yesterday, "city_tier": "B", "mode": "own_car", "distance_km": "150"}
    claim = client.post(f"{C}/travel", headers=org["manager"], data=trip)
    assert claim.status_code == 201 and claim.json()["approval_request_id"]


# ---- Payroll ----------------------------------------------------------------------------------------------
def test_employee_month_calculation(db, org):
    y, m = 2026, 11  # 30 days
    emp = org["staff"]
    rules = {k: statutory.DEFAULTS[k] for k in ("pf", "esic", "pt", "payroll")}
    days = [AttendanceDay(employee_id=emp.id, day=date(y, m, d), status="present", flags=[]) for d in range(1, 31)]
    days[3].status, days[4].status = "absent", "half_day"
    profile = PayProfile(employee_id=emp.id, uan="100000000001", pf_applicable=True, pt_state="Gujarat")
    approved = [Claim(amount_approved=999)]
    r = pay.employee_month(db, emp, y, m, rules, profile, approved, 120, days, unpaid_leave_days=1)
    assert r["lop_days"] == 2.5 and r["paid_days"] == 27.5
    assert r["earnings"]["basic"] == 18333 and r["earnings"]["hra"] == 9167  # 20000 x 27.5/30, 10000 x 27.5/30
    assert r["earnings"]["overtime"] == 385  # 20000/208 x 2 x 2h = 384.6
    assert r["earnings"]["reimbursements"] == 999
    assert r["deductions"]["pf"] == 1800  # 12% of 15,000 ceiling
    assert r["deductions"]["esic"] == 0 and not r["statutory"]["esic_eligible"]  # fixed gross 40,000 > 21,000
    assert r["deductions"]["pt"] == 200
    assert r["net_pay"] == r["gross"] + 999 - 2000


def test_joining_mid_month_and_esic(db):
    emp = make_employee(db, joining_date=date(2026, 11, 16), salary_structure=salary(9000, 4500, 3000))
    rules = {k: statutory.DEFAULTS[k] for k in ("pf", "esic", "pt", "payroll")}
    r = pay.employee_month(db, emp, 2026, 11, rules, None, [], 0, [], 0)
    assert r["paid_days"] == 15 and r["earnings"]["basic"] == 4500
    assert r["statutory"]["esic_eligible"] and r["deductions"]["esic"] == 62  # 8,250 x 0.75% = 61.875 -> 62
    assert r["deductions"]["pt"] == 0  # Gujarat: up to 12,000 nil
    assert any("Employed 15 of 30" in n for n in r["notes"])


def test_ctc_only_structure_uses_the_configured_split(db):
    emp = make_employee(db, salary_structure={"ctc_annual": 1200000})
    comps, notes = pay.monthly_structure(emp, statutory.DEFAULTS["payroll"]["fallback_split"])
    assert comps == {"basic": 40000, "hra": 20000, "special_allowance": 35000, "other_allowances": 5000} and notes


def test_payroll_run_lifecycle_files_and_unlock(client, db, org):
    y, m = last_month()
    staff, other = org["staff"], org["other_emp"]
    db.add_all([PayProfile(employee_id=staff.id, uan="100000000001"), PayProfile(employee_id=other.id, uan="100000000002", esic_number="3100000001")])
    db.add(OvertimeEntry(employee_id=staff.id, day=date(y, m, 3), minutes=120, status="approved"))
    db.add(OvertimeEntry(employee_id=staff.id, day=date(y, m, 4), minutes=600, status="rejected"))
    db.add(Claim(employee_id=staff.id, kind="reimbursement", category="internet", bill_date=date(y, m, 5), amount_claimed=500,
                 amount_eligible=500, amount_approved=500, status="approved"))
    db.commit()
    hr, admin = org["hr"], org["admin"]
    run = client.post(f"{P}/runs", headers=hr, json={"year": y, "month": m}).json()
    assert run["status"] == "draft" and run["totals"]["employees"] >= 3
    assert client.post(f"{P}/runs", headers=hr, json={"year": y, "month": m}).status_code == 409
    slips = {s["employee"]["id"]: s for s in client.get(f"{P}/runs/{run['id']}/payslips", headers=hr).json()["items"]}
    assert slips[staff.id]["earnings"]["overtime"] == statutory.rupees(20000 / 208 * 2 * 2)  # only approved OT
    assert slips[staff.id]["earnings"]["reimbursements"] == 500
    assert slips[other.id]["statutory"]["esic_eligible"] and slips[other.id]["deductions"]["esic"] > 0
    assert client.post(f"{P}/runs/{run['id']}/lock", headers=hr).status_code == 400  # must be reviewed first
    assert client.post(f"{P}/runs/{run['id']}/review", headers=hr).json()["status"] == "reviewed"
    assert client.post(f"{P}/runs/{run['id']}/compute", headers=hr).status_code == 400  # reviewed runs can't be recomputed
    locked = client.post(f"{P}/runs/{run['id']}/lock", headers=hr).json()
    assert locked["status"] == "locked" and {f["kind"] for f in locked["files"]} == {"pf_ecr", "esic", "pt_register", "salary_register", "salary_register_pdf"}
    assert {c["kind"] for c in locked["challans"]} == {"pf", "esic", "pt"}
    db.expire_all()
    assert db.scalar(select(Claim).where(Claim.employee_id == staff.id)).status == "paid"
    ecr_file = next(f for f in locked["files"] if f["kind"] == "pf_ecr")
    ecr = client.get(f"{CO}/files/{ecr_file['id']}/download", headers=hr).text
    line = next(ln for ln in ecr.splitlines() if ln.startswith("100000000001#~#"))
    fields = line.split("#~#")
    assert len(fields) == 11 and fields[1] == "ASHA PATEL" and fields[3] == "15000" and fields[6] == "1800" and fields[7] == "1250"
    # employee sees own payslip (locked) and PDF; not others'
    mine = client.get(f"{P}/payslips", headers=org["employee"]).json()
    assert [s["employee"]["id"] for s in mine] == [staff.id]
    pdf = client.get(f"{P}/payslips/{mine[0]['id']}/pdf", headers=org["employee"])
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert client.get(f"{P}/payslips/{slips[other.id]['id']}", headers=org["employee"]).status_code == 404
    # locked = immutable; unlock only by admin with a reason (audited)
    assert client.post(f"{P}/runs/{run['id']}/compute", headers=hr).status_code == 400
    assert client.post(f"{P}/runs/{run['id']}/unlock", headers=hr, json={"reason": "Correction needed"}).status_code == 403
    assert client.post(f"{P}/runs/{run['id']}/unlock", headers=admin, json={"reason": "x"}).status_code == 422
    assert client.post(f"{P}/runs/{run['id']}/unlock", headers=admin, json={"reason": "Wrong overtime for Asha"}).json()["status"] == "reviewed"
    log = db.scalar(select(AuditLog).where(AuditLog.action == "unlock", AuditLog.entity_type == "pay_runs"))
    assert log is not None and "Wrong overtime" in str(log.new_values)
    db.expire_all()
    assert db.scalar(select(Claim).where(Claim.employee_id == staff.id)).status == "approved"


def test_lop_from_attendance_reduces_pay(client, db, org):
    y, m = last_month()
    staff = org["staff"]
    first = date(y, m, 1)
    working = [first + timedelta(days=i) for i in range(10) if (first + timedelta(days=i)).weekday() != 6][:3]
    for d in working:
        db.add(AttendanceDay(employee_id=staff.id, day=d, status="absent", flags=["absent"]))
    db.commit()
    run = client.post(f"{P}/runs", headers=org["hr"], json={"year": y, "month": m}).json()
    slip = next(s for s in client.get(f"{P}/runs/{run['id']}/payslips", headers=org["hr"]).json()["items"] if s["employee"]["id"] == staff.id)
    assert slip["lop_days"] == 3 and slip["paid_days"] == slip["days_in_month"] - 3


def test_overtime_decided_by_manager_not_self(client, db, org):
    o = OvertimeEntry(employee_id=org["staff"].id, day=date.today() - timedelta(days=1), minutes=90)
    mine = OvertimeEntry(employee_id=org["manager_emp"].id, day=date.today() - timedelta(days=1), minutes=90)
    db.add_all([o, mine])
    db.commit()
    assert client.post(f"{A}/overtime/{o.id}/decide", headers=org["employee"], json={"decision": "approved"}).status_code == 403
    assert client.post(f"{A}/overtime/{mine.id}/decide", headers=org["manager"], json={"decision": "approved"}).status_code == 403
    assert client.post(f"{A}/overtime/{o.id}/decide", headers=org["manager"], json={"decision": "rejected"}).status_code == 400  # note needed
    assert client.post(f"{A}/overtime/{o.id}/decide", headers=org["manager"], json={"decision": "approved"}).json()["status"] == "approved"


def test_statutory_settings_new_version(client, org):
    body = {"kind": "pt", "effective_from": (date.today() + timedelta(days=40)).isoformat(),
            "config": {**PT, "states": {**PT["states"], "Gujarat": {"slabs": [{"above": 0, "amount": 0}, {"above": 15000, "amount": 200}]}}}}
    assert client.post(f"{CO}/settings", headers=org["manager"], json=body).status_code == 403
    assert client.post(f"{CO}/settings", headers=org["hr"], json=body).status_code == 201
    rows = client.get(f"{CO}/settings", headers=org["hr"]).json()
    assert any(r["kind"] == "pt" and not r["current"] for r in rows)
    assert client.post(f"{CO}/settings", headers=org["hr"], json={**body, "config": {"default_state": "Goa", "states": {}}}).status_code == 400


# ---- Scope & permissions ---------------------------------------------------------------------------------------
def test_attendance_scope(client, db, org):
    d = date.today() - timedelta(days=1)
    for e in (org["staff"], org["other_emp"], org["manager_emp"]):
        db.add(AttendanceDay(employee_id=e.id, day=d, status="present", flags=[]))
    db.commit()
    ids = lambda h: {r["employee"]["id"] for r in client.get(f"{A}/daily", headers=h, params={"day": d.isoformat()}).json()["items"]}  # noqa: E731
    assert ids(org["employee"]) == {org["staff"].id}
    assert ids(org["manager"]) == {org["staff"].id, org["manager_emp"].id}
    assert ids(org["hr"]) >= {org["staff"].id, org["other_emp"].id, org["manager_emp"].id}
    assert client.get(f"{A}/calendar", headers=org["employee"], params={"employee_id": org["other_emp"].id}).status_code == 404
    assert client.get(f"{A}/calendar", headers=org["manager"], params={"employee_id": org["staff"].id}).status_code == 200


HR_ONLY = [("GET", f"{P}/runs"), ("POST", f"{P}/runs"), ("POST", f"{A}/process"), ("POST", f"{A}/shifts"), ("GET", f"{A}/profiles"),
           ("POST", f"{A}/import/preview"), ("POST", f"{L}/types"), ("POST", f"{L}/holidays"), ("POST", f"{L}/balances/adjust"),
           ("GET", f"{CO}/files"), ("POST", f"{CO}/settings"), ("GET", f"{CO}/settings"), ("PUT", f"{CO}/challans/1"),
           ("GET", f"{A}/anomalies"), ("POST", f"{P}/runs/1/lock"), ("POST", f"{P}/runs/1/unlock")]


def test_employee_is_refused_hr_endpoints_and_every_route_needs_login(client, org):
    for method, url in HR_ONLY:
        assert client.request(method, url, headers=org["employee"], json={}).status_code == 403, (method, url)
    paths = [p for p in client.app.openapi()["paths"] if p.startswith(("/api/v1/attendance", "/api/v1/leave", "/api/v1/payroll",
                                                                        "/api/v1/claims", "/api/v1/compliance"))]
    assert len(paths) > 40
    import re

    for p in paths:
        for method in client.app.openapi()["paths"][p]:
            assert client.request(method.upper(), re.sub(r"\{[^}]+\}", "1", p), json={}).status_code == 401, p


def test_hr_is_never_refused(client, org):
    import re

    for p, ops in client.app.openapi()["paths"].items():
        if p.startswith(("/api/v1/attendance", "/api/v1/leave", "/api/v1/payroll", "/api/v1/claims", "/api/v1/compliance")):
            for method in ops:
                if method == "delete" or p.endswith("/unlock"):
                    continue
                assert client.request(method.upper(), re.sub(r"\{[^}]+\}", "1", p), headers=org["hr"], json={}).status_code != 403, p


def test_payroll_run_is_not_visible_to_managers(client, org):
    assert client.get(f"{P}/runs", headers=org["manager"]).status_code == 403
    assert client.get(f"{P}/payslips", headers=org["manager"]).status_code == 200  # own payslips only
    assert client.get(f"{P}/payslips", headers=org["manager"], params={"employee_id": org["staff"].id}).json() == []
