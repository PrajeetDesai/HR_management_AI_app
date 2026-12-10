"""
Browser coverage for Workforce Planning, Employee Relations and Strategic.

- Appraisal cycle: HR creates and launches a cycle -> employee self review -> manager review -> rating shown.
- Grievance: employee logs one (category suggested automatically) -> HR overrides and resolves -> employee sees it.
- Every new screen in dark mode and at phone width, with no console errors.
"""
from __future__ import annotations

import re
import uuid
from datetime import date

from playwright.sync_api import expect

from e2e.conftest import login, logout

SCREENS = [("/#/workforce-planning", "Workforce planning"), ("/#/workforce-planning/skills", "Skills & gaps"),
           ("/#/workforce-planning/movements", "Movements & bench"), ("/#/workforce-planning/training", "Training"),
           ("/#/employee-relations", "Engagement surveys"), ("/#/employee-relations/grievances", "Grievances"),
           ("/#/employee-relations/appraisals", "Appraisals"), ("/#/employee-relations/engagement", "Feedback & events"),
           ("/#/employee-relations/cases", "Cases"), ("/#/strategic", "Strategic")]


def _toast(page, text):
    expect(page.locator("#toasts").get_by_text(text).first).to_be_visible()


def test_appraisal_cycle_end_to_end(page):
    name = f"E2E review {uuid.uuid4().hex[:6]}"
    year = date.today().year
    login(page, "hr")
    page.goto("/#/employee-relations/appraisals")
    page.get_by_role("tab", name="Cycles").click()
    page.get_by_role("button", name="New cycle").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Name").fill(name)
    drawer.get_by_label("Period from").fill(f"{year}-01-01")
    drawer.get_by_label("Period to").fill(f"{year}-12-31")
    drawer.get_by_role("button", name="Save cycle").click()
    _toast(page, "Cycle saved")
    card = page.locator("section.card").filter(has_text=name)
    card.get_by_role("button", name="Launch").click()
    _toast(page, "Cycle launched")
    logout(page)

    login(page, "employee")
    page.goto("/#/employee-relations/appraisals")
    card = page.locator("section.card").filter(has_text=name)
    selects = card.locator("select")
    expect(selects.first).to_be_visible()
    for i in range(selects.count()):
        selects.nth(i).select_option("4")
    card.get_by_label("Comments: achievements and challenges").fill("Shipped the payroll module on time.")
    card.get_by_role("button", name="Submit self review").click()
    _toast(page, "Self review submitted")
    logout(page)

    login(page, "manager")
    page.goto("/#/employee-relations/appraisals")
    page.get_by_role("tab", name="Team reviews").click()
    row = page.locator("li").filter(has_text="Asha Patel").filter(has_text=name)
    row.get_by_role("button", name="Review Asha Patel").click()
    drawer = page.get_by_role("dialog")
    selects = drawer.locator("select")
    for i in range(selects.count()):
        selects.nth(i).select_option("4")
    drawer.get_by_label("Comments for the employee").fill("Strong year.")
    drawer.get_by_role("button", name="Submit review").click()
    _toast(page, "Review submitted: Exceeds expectations")
    logout(page)

    login(page, "employee")
    page.goto("/#/employee-relations/appraisals")
    card = page.locator("section.card").filter(has_text=name)
    expect(card.get_by_text(re.compile(r"Exceeds expectations · 4"))).to_be_visible()
    expect(card.get_by_text("Strong year.")).to_be_visible()


def test_hr_adds_and_edits_a_kpi(page):
    """6.11 from the screens: add a KPI for a role, then change its target."""
    name = f"E2E KPI {uuid.uuid4().hex[:6]}"
    login(page, "hr")
    page.goto("/#/employee-relations/appraisals")
    page.get_by_role("tab", name="KPIs by role").click()
    page.get_by_role("button", name="Add KPI").click()
    modal = page.get_by_role("dialog")
    modal.get_by_label("Role").select_option(label="HR Executive")
    modal.get_by_label("KPI").fill(name)
    modal.get_by_label("Target").fill("Within 2 days")
    modal.get_by_role("button", name="Add").click()
    _toast(page, "KPI added")
    page.get_by_role("button", name=f"Edit {name}").click()
    modal = page.get_by_role("dialog")
    expect(modal).to_have_count(1)
    modal.get_by_label("Target").fill("Within 1 day")
    modal.get_by_role("button", name="Save").click()
    _toast(page, "KPI saved")
    expect(page.locator("li").filter(has_text=name)).to_contain_text("Target: Within 1 day")


def test_grievance_flow(page):
    subject = f"Salary not credited {uuid.uuid4().hex[:4]}"
    login(page, "employee")
    page.goto("/#/employee-relations/grievances")
    page.get_by_role("button", name="Raise a grievance").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Subject").fill(subject)
    drawer.get_by_label("What happened?").fill("My salary for last month has not been credited and my reimbursement is pending for weeks.")
    expect(drawer.get_by_text(re.compile("Looks like Compensation"))).to_be_visible()
    drawer.get_by_role("button", name="Submit grievance").click()
    _toast(page, re.compile(r"Grievance GRV-\d+ submitted"))
    expect(page.locator("li").filter(has_text=subject)).to_be_visible()
    logout(page)

    login(page, "hr")
    page.goto("/#/employee-relations/grievances")
    row = page.locator("li").filter(has_text=subject)
    expect(row.get_by_text("Asha Patel", exact=False)).to_be_visible()
    row.get_by_role("button", name=re.compile("^Open GRV-")).click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Category").select_option("policy")
    drawer.get_by_label("Status").select_option("resolved")
    drawer.get_by_label("Resolution").fill("Payroll re-run done; amount credited on Friday.")
    drawer.get_by_role("button", name="Save").click()
    _toast(page, "Grievance updated")
    page.keyboard.press("Escape")
    expect(page.locator("li").filter(has_text=subject).get_by_text("set by HR", exact=False)).to_be_visible()
    logout(page)

    login(page, "employee")
    page.goto("/#/employee-relations/grievances")
    row = page.locator("li").filter(has_text=subject)
    expect(row.get_by_text("Resolved")).to_be_visible()
    row.get_by_role("button", name=re.compile("^Open GRV-")).click()
    expect(page.get_by_role("dialog").get_by_text("Payroll re-run done; amount credited on Friday.")).to_be_visible()


def test_new_screens_in_dark_mode(page):
    login(page, "hr")
    page.get_by_role("button", name=re.compile("change theme", re.I)).click()
    page.get_by_role("menuitem", name="Dark").click()
    for path, title in SCREENS:
        page.goto(path)
        expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
    page.goto("/#/workforce-planning/skills")
    expect(page.locator(".heatmap")).to_be_visible()
    bg = page.evaluate("getComputedStyle(document.querySelector('.card')).backgroundColor")
    assert sum(int(x) for x in re.findall(r"\d+", bg)[:3]) < 200, bg


def test_new_screens_fit_phone_width(mobile_page):
    login(mobile_page, "hr")
    for path, title in SCREENS:
        mobile_page.goto(path)
        expect(mobile_page.get_by_role("heading", name=title, exact=True)).to_be_visible()
        mobile_page.wait_for_timeout(300)
        assert mobile_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2"), path


def test_employee_cannot_open_cases(page):
    login(page, "employee")
    page.goto("/#/employee-relations")
    expect(page.get_by_role("link", name="Cases")).to_have_count(0)
    page.goto("/#/employee-relations/appraisals")
    expect(page.get_by_role("tab", name="Cycles")).to_have_count(0)
    expect(page.get_by_role("tab", name="My appraisal")).to_be_visible()
