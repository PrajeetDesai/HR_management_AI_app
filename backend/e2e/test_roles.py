"""
What each role may see and do in every module: the menu, every page (open or "Access denied"), its tabs and its main buttons.
On the way, every page that opens is checked at phone, tablet and desktop width, without errors in the browser console.

The API enforces the same rules: see tests/test_access.py and tests/test_roles.py.
"""
from __future__ import annotations

import pytest
from playwright.sync_api import expect

from e2e.conftest import login

ALL = {"admin", "hr", "manager", "employee"}
STAFF = {"admin", "hr", "manager"}
HR = {"admin", "hr"}
WIDTHS = {390: 844, 768: 1024, 1366: 900}

MENU = {
    "Dashboard": ALL, "Employees": ALL, "Approvals": ALL, "Notifications": ALL, "Recruitment": STAFF, "Onboarding": STAFF, "Attendance & Payroll": ALL,
    "Workforce Planning": STAFF, "Employee Relations": ALL, "Strategic": STAFF, "Compliance & Exit": HR, "Exit": {"manager", "employee"}, "Analytics": STAFF,
    "Settings": ALL, "Privacy (DPDP)": HR, "Design System": {"admin"},
}

# page: (heading, who may open it, {tab or button on it: who has it})
PAGES = {
    "/": ("Good", ALL, {}),
    "/employees": ("Employees", ALL, {"Add employee": HR}),
    "/approvals": ("Approvals", ALL, {"Waiting for me": ALL, "My requests": ALL, "New request": ALL}),
    "/notifications": ("Notifications", ALL, {}),
    "/recruitment": ("Jobs", STAFF, {"New requisition": STAFF, "Offer template": HR}),
    "/recruitment/candidates": ("Candidates", STAFF, {"Upload resumes": STAFF, "Import from portal": STAFF, "Add candidate": STAFF, "Export CSV": HR, "Skills list": HR}),
    "/recruitment/pipeline": ("Hiring pipeline", STAFF, {}),
    "/recruitment/vendors": ("Recruitment vendors", STAFF, {"Add vendor": STAFF}),
    "/onboarding": ("Onboarding", STAFF, {"Add joiner": HR}),
    "/onboarding/induction": ("Induction", STAFF, {"Schedule session": HR}),
    "/attendance-payroll": ("Attendance", ALL, {"My calendar": ALL, "Overtime": ALL, "Daily": STAFF, "Unusual patterns": STAFF, "Process attendance": HR}),
    "/attendance-payroll/leave": ("Leave", ALL, {"Apply for leave": ALL, "My leave": ALL, "Holidays": ALL, "Team calendar": STAFF, "Leave types": HR}),
    "/attendance-payroll/claims": ("Claims", ALL, {"Reimbursement": ALL, "Travel claim": ALL, "Policy": ALL, "All claims": HR, "Team claims": {"manager"}}),
    "/attendance-payroll/payslips": ("Payslips", ALL, {}),
    "/attendance-payroll/payroll": ("Payroll runs", HR, {"Run payroll": HR}),
    "/attendance-payroll/roster": ("Roster", HR, {"New shift": HR, "Assign shift": HR}),
    "/attendance-payroll/biometric": ("Biometric data", HR, {"Import punches": HR, "Device IDs": HR}),
    "/workforce-planning": ("Workforce planning", STAFF, {"Headcount": STAFF, "Sites": STAFF, "Plan headcount": HR}),
    "/workforce-planning/skills": ("Skills & gaps", STAFF, {"Skills matrix": STAFF, "Gap analysis": STAFF, "Assess a skill": STAFF}),
    "/workforce-planning/movements": ("Movements & bench", STAFF, {"Billable & bench": STAFF, "Transfer employee": HR}),
    "/workforce-planning/training": ("Training", STAFF, {"Nominate": STAFF, "Schedule training": HR}),
    "/employee-relations": ("Engagement surveys", ALL, {"New survey": HR, "Results": HR}),
    "/employee-relations/grievances": ("Grievances", ALL, {"Raise a grievance": ALL, "My grievances": ALL, "All grievances": HR}),
    "/employee-relations/appraisals": ("Appraisals", ALL, {"My appraisal": ALL, "Team reviews": STAFF, "Increments": STAFF, "Cycles": HR, "KPIs by role": HR}),
    "/employee-relations/engagement": ("Feedback & events", ALL, {"Give feedback": ALL, "Events": ALL, "Team feedback": STAFF}),
    "/employee-relations/cases": ("Cases", STAFF, {"New Issue case": STAFF}),
    "/strategic": ("Strategic", STAFF, {"Decision log": STAFF, "Conflict management": STAFF}),
    "/compliance-exit": ("Compliance", HR, {}),
    "/compliance-exit/statutory": ("Statutory settings", HR, {"New version": HR}),
    "/compliance-exit/exits": ("Exits", ALL, {"Resign": ALL, "My clearances": ALL, "Handovers to me": ALL, "Record an exit": HR, "Reasons for leaving": HR}),
    "/compliance-exit/contractors": ("Contractor documents", HR, {"Add contractor": HR}),
    "/compliance-exit/labour-laws": ("Labour law updates", HR, {"Add update": HR}),
    "/analytics": ("Analytics", STAFF, {"Export Excel": HR, "Export PDF": HR}),
    "/analytics/attrition": ("Attrition risk", HR, {"Retrain": HR}),
    "/analytics/forecast": ("Forecast", STAFF, {"Retrain": HR, "Export Excel": HR}),
    "/analytics/utilization": ("Utilization", STAFF, {"Export Excel": HR}),
    "/analytics/costs": ("Costs", HR, {"Export Excel": HR}),
    "/analytics/turnaround": ("Turnaround", STAFF, {"Set targets": HR}),
    "/analytics/models": ("Models", HR, {"Retrain all": HR}),
    "/settings": ("Settings", ALL, {"Appearance": ALL, "Security": ALL, "Users": HR, "Audit log": HR, "Employee codes": HR, "Exit policy": HR, "Analytics": HR,
                                    "Roles & permissions": {"admin"}}),
    "/privacy": ("Privacy requests", HR, {}),
    "/design-system": ("Design system", {"admin"}, {}),
}


@pytest.fixture
def errors(page):
    """Anything that went wrong in the browser: console errors, broken scripts and failed requests."""
    found: list[str] = []
    page.on("console", lambda m: m.type == "error" and found.append(m.text))
    page.on("pageerror", lambda e: found.append(str(e)))
    page.on("response", lambda r: r.status >= 400 and found.append(f"{r.status} {r.request.method} {r.url}"))
    return found


def _open(page, path: str) -> None:
    if page.url.partition("#")[2] != path:
        page.evaluate("() => { document.querySelector('#main').before = true }")
        page.goto(f"/#{path}")
        page.wait_for_function("() => document.querySelector('#main').before !== true")  # every page has its own <main>
    expect(page.locator("main h1, main .empty-state, main .empty").first).to_be_visible()
    if path != "/design-system":  # shows loading states as samples
        expect(page.locator("main .skeleton, main .is-loading, main [aria-busy=true]")).to_have_count(0)


def _too_wide(page) -> int:
    """How many pixels the page is wider than the window, once the menu has finished moving."""
    extra = 0
    for _ in range(20):
        extra = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        if extra <= 0:
            return 0
        page.wait_for_timeout(100)
    return extra


@pytest.mark.parametrize("role", ["admin", "hr", "manager", "employee"])
def test_role_sees_only_what_it_may(page, errors, role):
    login(page, role)
    assert page.locator("#sidebar .nav-link .nav-text").all_inner_texts() == [item for item, roles in MENU.items() if role in roles]
    problems = []
    for path, (heading, roles, parts) in PAGES.items():
        _open(page, path)
        main = page.locator("main")
        if role not in roles:
            if "Access denied" not in main.inner_text():
                problems.append(f"{path} opens for {role}")
            continue
        expect(main.locator("h1").first).to_contain_text(heading)
        for name, owners in parts.items():
            part = main.get_by_role("tab", name=name).or_(main.get_by_role("button", name=name, exact=True))
            if role in owners:
                expect(part.first, f"{path}: {name!r} for {role}").to_be_visible()
            elif part.count():
                problems.append(f"{path}: {name!r} shown for {role}")
        for width, height in WIDTHS.items():
            page.set_viewport_size({"width": width, "height": height})
            extra = _too_wide(page)
            if extra:
                problems.append(f"{path} is {extra}px too wide at {width}px")
    assert problems == []
    assert errors == []
