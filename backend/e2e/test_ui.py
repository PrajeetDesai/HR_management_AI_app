"""End-to-end UI tests: login, roles, approvals, theme, responsive layout."""
from __future__ import annotations

import re
import time

import pytest
from playwright.sync_api import expect

from e2e.conftest import BASE_URL, PASSWORD, USERS, login, logout
from e2e.flows import choose


# ---- Authentication ----------------------------------------------------------
def test_wrong_password_shows_friendly_message(page):
    page.goto("/#/login")
    page.get_by_label("Email").fill(USERS["hr"])
    page.get_by_label("Password", exact=True).fill("not-the-password")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert").filter(has_text="Incorrect email or password")).to_be_visible()


def test_client_side_validation(page):
    page.goto("/#/login")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_text("Email is required")).to_be_visible()
    expect(page.get_by_label("Email")).to_have_attribute("aria-invalid", "true")


def test_login_session_survives_reload_and_logout_protects_pages(page):
    login(page, "admin")
    expect(page.get_by_role("link", name=re.compile(r"^Headcount"))).to_be_visible()
    page.reload()  # session restored from the refresh cookie
    expect(page.get_by_role("heading", level=1)).to_contain_text("Good")
    logout(page)
    page.goto("/#/employees")
    expect(page).to_have_url(f"{BASE_URL}/#/login")


def test_password_reset_request_is_generic(page):
    page.goto("/#/forgot-password")
    page.get_by_label("Email").fill("someone-unknown@example.com")
    page.get_by_role("button", name="Send reset link").click()
    expect(page.get_by_text("Check your inbox")).to_be_visible()


def test_theme_is_saved_per_user(page):
    login(page, "hr")
    page.get_by_role("button", name=re.compile("change theme", re.I)).click()
    page.get_by_role("menuitem", name="Dark").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    logout(page)
    page.evaluate("localStorage.clear()")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.get_by_label("Email").fill(USERS["hr"])
    page.get_by_label("Password", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")  # restored from the server
    page.get_by_role("button", name=re.compile("change theme", re.I)).click()
    page.get_by_role("menuitem", name="Light").click()


# ---- Roles -------------------------------------------------------------------
def test_hr_sees_everyone_and_admin_areas(page):
    login(page, "hr")
    page.get_by_role("link", name="Employees", exact=True).click()
    expect(page.get_by_role("button", name="Add employee")).to_be_visible()
    expect(page.get_by_text(re.compile(r"^Showing 1–20 of (8\d|9\d)$"))).to_be_visible()  # 50 seeded + onboarding hires + former employees (analytics history)
    page.get_by_role("link", name="Settings", exact=True).click()
    expect(page.get_by_role("tab", name="Audit log")).to_be_visible()
    expect(page.get_by_role("tab", name="Roles & permissions")).to_have_count(0)  # admin only


def test_employee_sees_only_own_record(page):
    login(page, "employee")
    page.get_by_role("link", name="Employees", exact=True).click()
    expect(page.get_by_text("Showing 1–1 of 1")).to_be_visible()
    expect(page.get_by_role("button", name="Add employee")).to_have_count(0)
    expect(page.get_by_role("link", name="Recruitment")).to_have_count(0)
    page.goto("/#/design-system")
    expect(page.get_by_text("Access denied")).to_be_visible()


def test_manager_sees_reporting_line(page):
    login(page, "manager")
    page.get_by_role("link", name="Employees", exact=True).click()
    summary = page.get_by_text(re.compile(r"Showing 1–\d+ of \d+"))
    expect(summary).to_be_visible()
    total = int(re.search(r"of (\d+)", summary.text_content()).group(1))
    assert 1 < total < 75  # fewer than the 80+ HR sees


def test_sensitive_data_masked_until_revealed(page):
    login(page, "hr")
    page.goto("/#/employees")
    page.get_by_placeholder("Search name, code or email").fill("EMP0004")
    expect(page.get_by_text("Showing 1–1 of 1")).to_be_visible()
    page.get_by_role("cell", name=re.compile("Asha Patel")).click()
    expect(page.get_by_text(re.compile(r"XXXX XXXX \d{4}"))).to_be_visible()
    page.get_by_role("button", name="Reveal").click()
    expect(page.get_by_text(re.compile(r"^\d{12}$")).first).to_be_visible()
    expect(page.get_by_text(re.compile(r"XXXX XXXX \d{4}"))).to_have_count(0)


def test_add_employee_form_validates_and_creates(page):
    login(page, "hr")
    page.goto("/#/employees")
    page.get_by_role("button", name="Add employee").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_role("button", name="Create employee").click()
    expect(drawer.get_by_text("Employee code is required")).to_be_visible()
    drawer.get_by_label("Employee code").fill("EMP9001")
    drawer.get_by_label("First name").fill("Test")
    drawer.get_by_label("Last name").fill("Joiner")
    drawer.get_by_label("Work email").fill("test.joiner@example.com")
    drawer.get_by_label("Joining date").fill("2026-11-01")
    drawer.get_by_label("Department").select_option(label="Finance")
    drawer.get_by_role("button", name="Create employee").click()
    expect(page.get_by_text("Employee created")).to_be_visible()


@pytest.mark.parametrize("path, button", [("/employees", "Add employee"), ("/analytics/turnaround", "Set targets"), ("/recruitment", "New requisition"),
                                          ("/attendance-payroll/leave", "Apply for leave"), ("/compliance-exit/exits", "Record an exit")])
def test_buttons_work_while_the_page_is_still_loading(page, path, button):
    login(page, "hr")
    # every answer of the server comes a second later
    page.add_init_script("(() => { const f = window.fetch; window.fetch = async (...a) => { if (!String(a[0]?.url || a[0]).includes('/auth/')) "
                         "await new Promise((done) => setTimeout(done, 1000)); return f(...a) } })()")
    page.goto("about:blank")
    page.goto(f"/#{path}")
    page.get_by_role("button", name=button).click()
    expect(page.get_by_role("dialog")).to_be_visible(timeout=15000)


def test_a_new_login_can_be_linked_to_an_employee(page):
    login(page, "admin")
    page.goto("/#/settings?tab=users")
    page.get_by_role("button", name="Add user").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Full name").fill("Linked Person")
    dialog.get_by_label("Email").fill("linked.person@example.com")
    choose(dialog.get_by_label("Employee record", exact=True), "(EMP0004)")
    dialog.get_by_label("Temporary password", exact=True).fill("N3w!Password#1")
    dialog.get_by_role("button", name="Create").click()
    expect(dialog.get_by_text("Another login is already linked to this employee.")).to_be_visible()
    choose(dialog.get_by_label("Employee record", exact=True), "(EMP0018)")
    dialog.get_by_role("button", name="Create").click()
    expect(page.get_by_text("User created")).to_be_visible()
    logout(page)
    page.get_by_label("Email").fill("linked.person@example.com")
    page.get_by_label("Password", exact=True).fill("N3w!Password#1")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("heading", level=1)).to_contain_text("Good")
    page.goto("/#/attendance-payroll/leave")
    expect(page.get_by_role("button", name="Apply for leave")).to_be_visible()  # only with an employee record


# ---- Approvals -----------------------------------------------------------------
def test_employee_request_approved_by_manager(page):
    title = f"Casual leave {int(time.time())}"
    login(page, "employee")
    page.get_by_role("link", name="Approvals", exact=True).click()
    page.get_by_role("button", name="New request").click()
    modal = page.get_by_role("dialog")
    modal.get_by_label("Request type").select_option(label="Leave Request")
    modal.get_by_label("Title").fill(title)
    modal.get_by_role("button", name="Submit").click()
    expect(page.get_by_text("Request submitted")).to_be_visible()
    page.keyboard.press("Escape")
    logout(page)

    login(page, "manager")
    page.get_by_role("link", name=re.compile(r"^Approvals")).click()
    page.get_by_role("link", name=f"Open request: {title}").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_role("button", name="Reject").click()
    expect(drawer.get_by_text("Please add a comment explaining the rejection")).to_be_visible()
    drawer.get_by_label("Comment").fill("Approved - enjoy!")
    drawer.get_by_role("button", name="Approve").click()
    expect(drawer.locator(".badge").filter(has_text="Approved")).to_be_visible()
    page.keyboard.press("Escape")
    logout(page)

    login(page, "employee")
    page.get_by_role("button", name=re.compile(r"Notifications, \d+ unread")).click()
    expect(page.get_by_text(f"Request approved: {title}")).to_be_visible()


# ---- Every page renders without errors -------------------------------------
def test_all_pages_render(page):
    login(page, "admin")
    for path, heading in [("/", "Good"), ("/employees", "Employees"), ("/approvals", "Approvals"), ("/notifications", "Notifications"),
                          ("/recruitment", "Jobs"), ("/onboarding", "Onboarding"), ("/attendance-payroll", "Attendance"),
                          ("/workforce-planning", "Workforce planning"), ("/employee-relations", "Engagement surveys"), ("/strategic", "Strategic"), ("/compliance-exit", "Compliance"),
                          ("/analytics", "Analytics"), ("/settings", "Settings"), ("/privacy", "Privacy"), ("/design-system", "Design system")]:
        page.goto(f"/#{path}")
        expect(page.locator("main h1").first).to_contain_text(heading)
    page.goto("/#/does-not-exist")
    expect(page.get_by_text("Page not found")).to_be_visible()


# ---- Background photo ----------------------------------------------------------------------
# Text never sits on the bare background photo: a card or a frosted panel is always under it (modern.css).
# The photo is blurred under a veil, so a panel that hides most of it (60% or more) keeps text readable.
BARE_TEXT = r"""() => {
  const covered = (el) => {
    const cs = getComputedStyle(el)
    if (cs.backgroundImage !== 'none') return true
    const bg = cs.backgroundColor
    if (bg === 'transparent' || bg === 'rgba(0, 0, 0, 0)') return false
    const m = bg.match(/\/\s*([\d.]+)\s*\)$/) || bg.match(/^rgba\(.*,\s*([\d.]+)\)$/)
    const alpha = m ? parseFloat(m[1]) : 1
    return alpha >= 0.6
  }
  const bare = new Set()
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
  while (walk.nextNode()) {
    const el = walk.currentNode.parentElement
    const text = walk.currentNode.textContent.trim()
    if (!text || !el || el.closest('.sr-only, [hidden], dialog:not([open])')) continue
    const r = el.getBoundingClientRect()
    if (!r.width || !r.height || getComputedStyle(el).visibility === 'hidden') continue
    let a = el
    while (a && a !== document.body && !covered(a)) a = a.parentElement
    if (a === document.body) bare.add(`${el.tagName.toLowerCase()}.${el.className}: ${text.slice(0, 40)}`)
  }
  return [...bare]
}"""


@pytest.mark.parametrize("role, paths", [
    ("admin", ["/", "/employees", "/approvals", "/recruitment", "/recruitment/jobs/1", "/recruitment/pipeline", "/recruitment/vendors", "/onboarding/1",
               "/attendance-payroll", "/attendance-payroll/payslips", "/attendance-payroll/payroll/1", "/compliance-exit/exits", "/compliance-exit/exits/1",
               "/workforce-planning/skills", "/employee-relations", "/analytics/models", "/analytics/costs", "/settings", "/design-system", "/does-not-exist"]),
    ("employee", ["/analytics", "/attendance-payroll"]),
])
def test_text_never_sits_on_the_bare_background_photo(page, role, paths):
    page.goto("/#/login")
    expect(page.get_by_role("button", name="Sign in")).to_be_visible()
    assert page.evaluate(BARE_TEXT) == []
    login(page, role)
    for path in paths:
        page.goto(f"/#{path}")
        expect(page.locator("main h1, main .empty-title").first).to_be_visible()
        # loaded (the design-system page shows loading placeholders on purpose)
        loading = "main :is(.skeleton, .is-loading, [aria-busy='true']):not(.ds-sheet *)"
        expect(page.locator(loading), f"{path} is still loading").to_have_count(0, timeout=20_000)
        assert page.evaluate(BARE_TEXT) == [], path


@pytest.mark.parametrize("broken", ["missing export", "not found"])
def test_an_app_that_cannot_start_says_so_instead_of_showing_an_empty_page(browser, server, broken):
    """Like a browser that still holds an old module from before an update (the app then does not start at all)."""
    context = browser.new_context(base_url=server)  # not the page fixture: this test makes JS errors on purpose
    page = context.new_page()
    old_ui = re.compile(r"/js/ui\.js$")
    page.route(old_ui, lambda route: route.fulfill(status=404, body="") if broken == "not found"
               else route.fulfill(status=200, content_type="text/javascript", body="export const old = 1\n"))
    page.goto("/#/login")
    expect(page.get_by_role("alert")).to_contain_text("HR Management System could not start")
    page.unroute(old_ui)
    page.get_by_role("button", name="Reload").click()
    expect(page.get_by_role("button", name="Sign in")).to_be_visible()
    expect(page.locator("#app > [data-boot]")).to_have_count(0)  # drawn: the 15-second check finds nothing to replace
    expect(page.get_by_text("could not start")).to_have_count(0)
    context.close()


def test_listeners_of_one_page_do_not_act_on_the_next(page):
    login(page, "hr")
    page.goto("/#/attendance-payroll/roster")
    expect(page.get_by_role("heading", level=1)).to_have_text("Roster")
    page.goto("/#/attendance-payroll/payroll")
    expect(page.get_by_role("heading", level=1)).to_have_text("Payroll runs")
    page.get_by_role("button", name="Run payroll").click()
    expect(page.get_by_role("dialog", name="Run payroll")).to_be_visible()
    assert page.locator("dialog[open]").count() == 1  # the roster's "new shift" form must not open as well


# ---- Responsive -------------------------------------------------------------------
def test_mobile_sidebar_is_off_canvas(mobile_page):
    page = mobile_page
    login(page, "admin")
    menu = page.get_by_role("button", name="Open menu")
    expect(menu).to_be_visible()
    menu.click()
    page.get_by_role("link", name="Employees", exact=True).click()
    expect(page).to_have_url(f"{BASE_URL}/#/employees")
    expect(page.locator(".sidebar-scrim")).to_have_count(0)  # closed after navigation
