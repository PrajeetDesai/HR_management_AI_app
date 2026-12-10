"""
Browser coverage for Attendance & Payroll and Compliance.

- Leave: employee applies -> manager approves in Approvals -> balance and request updated.
- Monthly payroll: HR recomputes last month's draft run -> reviews -> locks -> statutory files;
  the employee then downloads their own payslip.
- Every screen in dark mode and at phone width, with no console errors.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from playwright.sync_api import expect

from e2e.conftest import login, logout


def _toast(page, text):
    expect(page.locator("#toasts").get_by_text(text, exact=True).first).to_be_visible()


def _workday(weeks=3):
    d = date.today() + timedelta(days=7 * weeks)
    if d.month == 12 or (d.month == 11 and d.day > 20):
        d = date(d.year + (d.month == 12), 2, 2)
    return d - timedelta(days=d.weekday())  # a Monday


def test_leave_application_and_manager_approval(page):
    day = _workday()
    login(page, "employee")
    page.goto("/#/attendance-payroll/leave")
    expect(page.get_by_role("heading", name="Leave", exact=True)).to_be_visible()
    page.get_by_role("button", name="Apply for leave").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Leave type").select_option(label="Casual leave")
    drawer.get_by_label("From").fill(day.isoformat())
    drawer.get_by_label("To").fill((day + timedelta(days=1)).isoformat())
    drawer.get_by_label("Reason").fill("Sister's wedding")
    expect(drawer.get_by_text("2 working day(s)")).to_be_visible()
    drawer.get_by_role("button", name="Submit request").click()
    _toast(page, "Leave requested")
    expect(page.get_by_text("Casual leave · 2 days").first).to_be_visible()
    logout(page)

    login(page, "manager")
    page.goto("/#/approvals")
    page.get_by_role("link", name=re.compile(r"Open request: Casual leave: Asha Patel")).first.click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_role("button", name="Approve").click()
    _toast(page, "Approved")
    page.keyboard.press("Escape")
    page.goto("/#/attendance-payroll/leave?tab=team")
    expect(page.get_by_role("heading", name="Leave", exact=True)).to_be_visible()
    logout(page)

    login(page, "employee")
    page.goto("/#/attendance-payroll/leave")
    row = page.locator("li").filter(has_text="Casual leave · 2 days").first
    expect(row.locator(".badge").filter(has_text="Approved")).to_be_visible()


def test_hr_adds_a_leave_type_and_adjusts_a_balance(page):
    """3.3 from the screens: a new leave type, and a carried-forward balance and correction for one person."""
    login(page, "hr")
    page.goto("/#/attendance-payroll/leave?tab=types")
    page.get_by_role("button", name="New leave type").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Name").fill("Paternity leave")
    drawer.get_by_label("Code").fill("PTL")
    drawer.get_by_label("Days per year").fill("5")
    drawer.get_by_role("button", name="Add leave type").click()
    _toast(page, "Leave type added")
    tab = page.get_by_role("tabpanel")  # the visible tab
    expect(tab.locator("li").filter(has_text="Paternity leave")).to_contain_text("5 days/year")
    page.get_by_role("button", name="Edit Paternity leave").click()  # after a save, one click still opens one drawer
    expect(page.get_by_role("dialog")).to_have_count(1)
    page.keyboard.press("Escape")

    page.get_by_role("tab", name="Balances").click()
    who = tab.get_by_label("Employee")
    who.select_option(who.locator("option", has_text="Asha Patel").first.get_attribute("value"))
    earned = tab.locator("li").filter(has_text="Earned leave")
    expect(earned).to_contain_text("adjusted 0")
    earned.get_by_role("button", name="Adjust Earned leave").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Correction (days, + or -)").fill("2")
    drawer.get_by_role("button", name="Save").click()
    _toast(page, "Balance saved")
    expect(earned).to_contain_text("adjusted +2")
    earned.get_by_role("button", name="Adjust Earned leave").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Carried forward from last year (days)").fill("40")  # over the 30-day limit
    drawer.get_by_role("button", name="Save").click()
    expect(drawer.get_by_text("allows carrying forward at most 30 days")).to_be_visible()


def test_full_monthly_payroll_run(page):
    login(page, "hr")
    page.goto("/#/attendance-payroll/payroll")
    expect(page.get_by_role("heading", name="Payroll runs", exact=True)).to_be_visible()
    draft = page.locator("tr", has=page.locator(".badge", has_text="Draft")).first
    month = draft.get_by_role("link").inner_text()
    draft.get_by_role("link").click()
    expect(page.get_by_role("heading", name=f"Payroll: {month}")).to_be_visible()
    page.get_by_role("button", name="Recompute").click()
    _toast(page, "Payroll recomputed")
    expect(page.get_by_role("row").filter(has_text="Asha Patel").first).to_be_visible()
    page.get_by_role("button", name="Mark reviewed").click()
    _toast(page, "Marked as reviewed")
    page.get_by_role("button", name="Lock payroll").click()
    page.get_by_role("dialog").get_by_role("button", name="Lock payroll").click()
    _toast(page, "Payroll locked")
    for name in ("PF ECR file (EPFO upload)", "ESIC monthly contribution (upload)", "Professional Tax register", "Salary register (PDF)"):
        expect(page.get_by_text(name, exact=True)).to_be_visible()
    with page.expect_download() as dl:
        page.get_by_role("button", name=re.compile(r"Download ECR_")).click()
    assert "#~#" in open(dl.value.path(), encoding="utf-8").read()
    expect(page.get_by_role("button", name="Recompute")).to_have_count(0)  # locked: no edits
    page.goto("/#/compliance-exit")
    expect(page.get_by_role("heading", name=re.compile(month))).to_be_visible()
    logout(page)

    login(page, "employee")
    page.goto("/#/attendance-payroll/payslips")
    row = page.locator("li").filter(has_text=month)
    expect(row).to_be_visible()
    with page.expect_download() as dl:
        row.get_by_role("button", name=re.compile("Download")).click()
    assert open(dl.value.path(), "rb").read(4) == b"%PDF"
    row.get_by_role("button", name=re.compile("View")).click()
    expect(page.get_by_role("dialog").get_by_text("Net pay")).to_be_visible()


def test_reimbursement_with_bill(page, tmp_path):
    from fpdf import FPDF

    bill_day = date.today() - timedelta(days=4)
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for line in ("CITY BROADBAND", f"Bill date: {bill_day:%d/%m/%Y}", "Total amount: Rs. 799.00"):
        pdf.cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
    path = tmp_path / "bill.pdf"
    pdf.output(str(path))
    login(page, "employee")
    page.goto("/#/attendance-payroll/claims")
    page.get_by_role("button", name="Reimbursement").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Category").select_option("internet")
    drawer.locator("input[type=file]").set_input_files(str(path))
    expect(drawer.get_by_text("Read from the bill")).to_be_visible()
    expect(drawer.get_by_label("Amount (₹)")).to_have_value("799")
    drawer.get_by_role("button", name="Submit claim").click()
    expect(page.locator("#toasts").get_by_text("Claim submitted").first).to_be_visible()


SCREENS = [("/#/attendance-payroll", "Attendance"), ("/#/attendance-payroll/leave", "Leave"), ("/#/attendance-payroll/claims", "Claims"),
           ("/#/attendance-payroll/payslips", "Payslips"), ("/#/attendance-payroll/payroll", "Payroll runs"), ("/#/attendance-payroll/roster", "Roster"),
           ("/#/attendance-payroll/biometric", "Biometric data"), ("/#/compliance-exit", "Compliance"), ("/#/compliance-exit/statutory", "Statutory settings")]


def test_screens_in_dark_mode(page):
    login(page, "hr")
    page.get_by_role("button", name=re.compile("change theme", re.I)).click()
    page.get_by_role("menuitem", name="Dark").click()
    for path, title in SCREENS:
        page.goto(path)
        expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
    page.goto("/#/attendance-payroll")
    page.get_by_role("tab", name="My calendar").click()
    expect(page.locator(".mcal")).to_be_visible()
    bg = page.evaluate("getComputedStyle(document.querySelector('.card')).backgroundColor")
    assert sum(int(x) for x in re.findall(r"\d+", bg)[:3]) < 200, bg


def test_screens_fit_phone_width(mobile_page):
    login(mobile_page, "hr")
    for path, title in SCREENS:
        mobile_page.goto(path)
        expect(mobile_page.get_by_role("heading", name=title, exact=True)).to_be_visible()
        mobile_page.wait_for_timeout(300)
        assert mobile_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2"), path


def test_employee_sees_only_own_area(page):
    login(page, "employee")
    page.goto("/#/attendance-payroll/payroll")
    expect(page.get_by_role("heading", name="Access denied")).to_be_visible()
    page.goto("/#/compliance-exit")
    expect(page.get_by_role("heading", name="Access denied")).to_be_visible()
    page.goto("/#/attendance-payroll")
    expect(page.get_by_role("tab", name="Daily")).to_have_count(0)
    expect(page.get_by_role("tab", name="My calendar")).to_be_visible()
