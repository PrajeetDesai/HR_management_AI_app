"""
One person, the whole way through every module, in the browser:
hired -> onboarded -> attendance -> payroll -> appraisal -> exit -> visible in analytics.
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta

from playwright.sync_api import expect

from app.services.onboarding.verification import verhoeff_check_digit
from e2e.conftest import login, logout
from e2e.flows import approve, clear_department, complete_onboarding, hire, joiner_papers, open_exit, toast

TODAY = date.today()
YESTERDAY = TODAY - timedelta(days=1)
JOINED = (TODAY.replace(day=1) - timedelta(days=1)).replace(day=1)  # the first of last month, so yesterday is always a day at work


def _sign_in(page, email: str, password: str) -> None:
    page.goto("/#/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password", exact=True).fill(password)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("heading", level=1)).to_contain_text("Good")


def _headcount(page) -> tuple[int, int]:
    """Joined and left in the last twelve months, from Analytics > Overview."""
    page.goto("/#/analytics")
    card = page.locator(".kpi").filter(has_text=re.compile("^Headcount"))
    expect(card.get_by_text(re.compile(r"\d+ joined, \d+ left"))).to_be_visible()
    return tuple(int(n) for n in re.search(r"(\d+) joined, (\d+) left", card.inner_text()).groups())


def test_from_hire_to_analytics(page, tmp_path):
    page.set_default_timeout(15000)
    stamp = int(time.time())
    name = f"Nisha Rao{stamp % 10_000}"
    email = f"nisha.{stamp}@corp.example.com"
    base = f"5{stamp % 10_000_000_000:010d}"
    aadhaar = base + verhoeff_check_digit(base)
    pan = f"ABCPR{stamp % 10_000:04d}K"

    login(page, "hr")
    joined_before, left_before = _headcount(page)
    logout(page)

    # ---- Hire and onboard -------------------------------------------------------------------------
    hire(page, f"Flow Analyst {stamp}", name, f"nisha.{stamp}@example.com")
    login(page, "hr")
    papers = joiner_papers(tmp_path, name, aadhaar, pan, "14/08/1996")
    code, password = complete_onboarding(page, name, aadhaar=aadhaar, pan=pan, born="1996-08-14", papers=papers, email=email,
                                        joined=JOINED.isoformat(), designation="Software Engineer")

    # ---- Attendance: import the punches of yesterday, then read the day ------------------------------
    punches = tmp_path / "punches.csv"
    punches.write_text("Employee Code,Punch Time\n" + "".join(f"{code},{datetime.combine(YESTERDAY, datetime.min.time()):%Y-%m-%d} {t}\n" for t in ("09:28:00", "18:34:00")),
                       encoding="utf-8")
    page.goto("/#/attendance-payroll/biometric")
    page.locator("[data-picker] input[type=file]").set_input_files(str(punches))
    page.get_by_role("button", name="Read file").click()
    page.get_by_label("Employee column").select_option("Employee Code")
    page.get_by_label("Date and time column").select_option("Punch Time")
    page.get_by_role("button", name="Import punches").click()
    expect(page.get_by_text("2 punches imported, 0 duplicates skipped")).to_be_visible()
    page.goto("/#/attendance-payroll")
    page.get_by_label("Date", exact=True).fill(YESTERDAY.isoformat())
    page.get_by_placeholder("Name or code…").fill(code)
    row = page.get_by_role("row").filter(has_text=name)
    expect(row.get_by_text("09:28")).to_be_visible()
    expect(row.get_by_text("18:34")).to_be_visible()

    # ---- Payroll of this month --------------------------------------------------------------------------
    month = f"{TODAY:%B} {TODAY.year}"
    page.goto("/#/attendance-payroll/payroll")
    page.get_by_role("button", name="Run payroll").click()
    page.get_by_role("dialog").get_by_label("Month").fill(f"{TODAY:%Y-%m}")
    page.get_by_role("dialog").get_by_role("button", name="Compute").click()
    expect(page.get_by_role("heading", name=f"Payroll: {month}")).to_be_visible(timeout=30000)
    page.get_by_role("searchbox").first.fill(code)
    expect(page.get_by_role("row").filter(has_text=name)).to_be_visible()
    page.get_by_role("button", name="Mark reviewed").click()
    toast(page, "Marked as reviewed")
    page.get_by_role("button", name="Lock payroll").click()
    page.get_by_role("dialog").get_by_role("button", name="Lock payroll").click()
    expect(page.locator("#toasts").get_by_text("Payroll locked").first).to_be_visible(timeout=60000)

    # ---- Appraisal cycle --------------------------------------------------------------------------------
    cycle = f"Flow review {stamp}"
    page.goto("/#/employee-relations/appraisals")
    page.get_by_role("tab", name="Cycles").click()
    page.get_by_role("button", name="New cycle").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Name").fill(cycle)
    drawer.get_by_label("Period from").fill(f"{JOINED.year}-01-01")
    drawer.get_by_label("Period to").fill(f"{TODAY.year}-12-31")
    drawer.get_by_role("button", name="Save cycle").click()
    toast(page, "Cycle saved")
    page.locator("section.card").filter(has_text=cycle).get_by_role("button", name="Launch").click()
    toast(page, "Cycle launched")
    logout(page)

    # ---- The employee: own attendance, payslip, self review, resignation --------------------------------------
    _sign_in(page, email, password)
    page.goto("/#/attendance-payroll")
    if YESTERDAY.month != TODAY.month:
        page.get_by_label("Month").fill(f"{YESTERDAY:%Y-%m}")
    expect(page.get_by_text("09:28–18:34").first).to_be_attached()
    page.goto("/#/attendance-payroll/payslips")
    slip = page.locator("li").filter(has_text=month)
    with page.expect_download() as dl:
        slip.get_by_role("button", name=re.compile("Download")).click()
    assert open(dl.value.path(), "rb").read(4) == b"%PDF"
    page.goto("/#/employee-relations/appraisals")
    card = page.locator("section.card").filter(has_text=cycle)
    expect(card.locator("select").first).to_be_visible()
    for i in range(card.locator("select").count()):
        card.locator("select").nth(i).select_option("4")
    card.get_by_label("Comments: achievements and challenges").fill("Learnt the product quickly.")
    card.get_by_role("button", name="Submit self review").click()
    toast(page, "Self review submitted")
    logout(page)

    login(page, "manager")
    page.goto("/#/employee-relations/appraisals")
    page.get_by_role("tab", name="Team reviews").click()
    page.locator("li").filter(has_text=name).filter(has_text=cycle).get_by_role("button", name=f"Review {name}").click()
    drawer = page.get_by_role("dialog")
    expect(drawer.locator("select").first).to_be_visible()
    for i in range(drawer.locator("select").count()):
        drawer.locator("select").nth(i).select_option("4")
    drawer.get_by_label("Comments for the employee").fill("A strong start.")
    drawer.get_by_role("button", name="Submit review").click()
    toast(page, "Review submitted: Exceeds expectations")
    logout(page)

    _sign_in(page, email, password)
    page.goto("/#/employee-relations/appraisals")
    expect(page.locator("section.card").filter(has_text=cycle).get_by_text("A strong start.")).to_be_visible()
    page.goto("/#/compliance-exit/exits")
    page.get_by_role("button", name="Resign").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Reason").fill("Family is moving")
    drawer.get_by_role("button", name="Submit resignation").click()
    toast(page, "Resignation submitted")
    logout(page)

    # ---- Exit: approvals, clearance, settlement -------------------------------------------------------------------
    for role in ("manager", "admin", "hr"):  # manager, skip-level manager (the CEO is the admin login), HR
        approve(page, role, f"Resignation: {name}")
    open_exit(page, "hr", name)
    page.get_by_role("button", name="Change last day").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Last working day").fill(TODAY.isoformat())
    dialog.get_by_label(re.compile("Waive the notice shortfall")).check()
    dialog.get_by_role("button", name="Save").click()
    toast(page, "Last working day saved")
    page.get_by_role("tab", name="Clearance").click()
    for dept in ("IT", "Finance", "Admin", "Manager"):
        page.get_by_role("button", name=f"Update {dept}").click()
        clear_department(page)
    page.get_by_role("tab", name="Settlement").click()
    page.get_by_role("button", name="Calculate settlement").click()
    toast(page, "Settlement calculated")
    page.get_by_role("button", name="Send for approval").click()
    toast(page, "Settlement sent for approval")
    logout(page)
    for role in ("manager", "admin"):
        approve(page, role, f"Full & final settlement: {name}")
    open_exit(page, "hr", name)
    expect(page.get_by_text("Completed", exact=True)).to_be_visible()

    # ---- Analytics counts one more who joined and one more who left ------------------------------------------------
    joined_after, left_after = _headcount(page)
    assert (joined_after, left_after) == (joined_before + 1, left_before + 1)
    page.goto("/#/employees?status=exited")
    page.get_by_role("searchbox").first.fill(code)
    expect(page.get_by_role("row").filter(has_text=name)).to_be_visible()
    logout(page)

    # ---- An administrator closes the login; it no longer opens --------------------------------------------------------
    login(page, "admin")
    page.goto("/#/settings")
    page.get_by_role("tab", name="Users").click()
    page.get_by_placeholder("Name or email…").fill(email)
    page.get_by_role("row").filter(has_text=email).get_by_role("button", name="Deactivate").click()
    toast(page, "User updated")
    logout(page)
    page.goto("/#/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password", exact=True).fill(password)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert").first).to_be_visible()
    expect(page).to_have_url(re.compile("#/login"))
