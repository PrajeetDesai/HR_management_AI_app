"""
Browser coverage for Analytics.

- Dashboard filters change the figures, stay the same between screens, and can be reset.
- Excel and PDF export download real files for the filtered figures.
- Attrition risk with reasons (HR and Admin only), retraining, targets and thresholds.
- Every screen in dark mode and at phone width; what managers and employees can't see.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

from openpyxl import load_workbook
from playwright.sync_api import expect

from e2e.conftest import css_rgb, login, logout

AN = "/#/analytics"
SCREENS = [(AN, "Analytics"), (f"{AN}/attrition", "Attrition risk"), (f"{AN}/forecast", "Forecast"), (f"{AN}/utilization", "Utilization"),
           (f"{AN}/costs", "Costs"), (f"{AN}/turnaround", "Turnaround"), (f"{AN}/models", "Models")]


def _open(page, path, heading):
    page.goto(path)
    expect(page.get_by_role("heading", level=1)).to_have_text(heading)
    expect(page.locator("#main .skeleton")).to_have_count(0)
    expect(page.locator(".is-loading")).to_have_count(0)


def _kpi(page, label) -> str:
    return page.locator(".kpi").filter(has_text=re.compile(rf"^{label}")).locator(".kpi-value").first.get_attribute("data-count")


def _toast(page, text):
    expect(page.locator("#toasts").get_by_text(text).first).to_be_visible()


def _errors(page) -> list[str]:
    found: list[str] = []
    page.on("console", lambda m: m.type == "error" and found.append(m.text))
    page.on("pageerror", lambda e: found.append(str(e)))
    return found


def test_dashboard_filters(page):
    errors = _errors(page)
    login(page, "hr")
    _open(page, AN, "Analytics")
    everyone = _kpi(page, "Headcount")
    assert everyone.isdigit()
    bar = page.get_by_role("search", name="Filters")

    with page.expect_response(lambda r: "/analytics/overview" in r.url and "department_id=" in r.url):
        bar.get_by_label("Department").select_option(label="Engineering")
    expect(page.locator(".is-loading")).to_have_count(0)
    engineering = _kpi(page, "Headcount")
    assert int(engineering) < int(everyone)
    table = page.get_by_role("table", name="Departments")
    expect(table.get_by_role("row")).to_have_count(2)  # the heading and one department

    # another period: fewer months in the charts
    with page.expect_response(lambda r: "/analytics/overview" in r.url):
        bar.get_by_label("Period").select_option(label="Last 3 months")
    expect(page.locator(".is-loading")).to_have_count(0)
    page.get_by_text("Show data").nth(1).click()
    expect(page.get_by_role("table", name="Joiners and exits").get_by_role("row")).to_have_count(4)

    # filters stay when moving to another screen
    page.get_by_role("navigation", name="Analytics").get_by_role("link", name="Turnaround").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Turnaround")
    bar = page.get_by_role("search", name="Filters")
    expect(bar.get_by_label("Department").locator("option:checked")).to_have_text("Engineering")
    expect(bar.get_by_label("Period").locator("option:checked")).to_have_text("Last 3 months")

    # an end date before the start date is refused
    bar.get_by_label("To", exact=True).fill("2020-01-01")
    bar.get_by_label("To", exact=True).blur()
    expect(page.get_by_text("The end date must be on or after the start date.")).to_be_visible()

    page.get_by_role("button", name="Reset filters").click()
    expect(page.get_by_role("search", name="Filters").get_by_label("Department").locator("option:checked")).to_have_text("All departments")
    page.get_by_role("navigation", name="Analytics").get_by_role("link", name="Overview").click()
    expect(page.locator(".kpi").first).to_be_visible()
    expect(page.locator("#main .skeleton")).to_have_count(0)
    assert _kpi(page, "Headcount") == everyone
    assert errors == []


def test_excel_and_pdf_export(page):
    login(page, "hr")
    _open(page, AN, "Analytics")
    page.get_by_role("search", name="Filters").get_by_label("Department").select_option(label="Engineering")
    expect(page.locator(".is-loading")).to_have_count(0)
    with page.expect_download() as info:
        page.get_by_role("button", name="Export Excel").click()
    _toast(page, "Export ready")
    assert re.fullmatch(r"HR_analytics_all_\d{4}-\d\d-\d\d\.xlsx", info.value.suggested_filename)
    book = load_workbook(io.BytesIO(Path(info.value.path()).read_bytes()))
    assert {"Summary", "Headcount by month", "Attrition risk", "Cost by employee", "Utilization by month", "Turnaround against target"} <= set(book.sheetnames)
    assert "Engineering" in book["Summary"]["A2"].value
    assert {row[2].value for row in book["Attrition risk"].iter_rows(min_row=2)} == {"Engineering"}

    # another screen exports only its own section - once (listeners of the first screen are gone)
    downloads = []
    page.on("download", lambda d: downloads.append(d.suggested_filename))
    _open(page, f"{AN}/costs", "Costs")
    with page.expect_download() as info:
        page.get_by_role("button", name="Export PDF").click()
    assert info.value.suggested_filename.startswith("HR_analytics_costs_")
    assert Path(info.value.path()).read_bytes().startswith(b"%PDF")
    page.wait_for_timeout(1500)
    assert len(downloads) == 1


def test_attrition_risk_with_reasons_and_retraining(page):
    errors = _errors(page)
    login(page, "hr")
    _open(page, f"{AN}/attrition", "Attrition risk")
    expect(page.get_by_text("An estimate, not a decision")).to_be_visible()
    version = int(re.search(r"Model version (\d+)", page.locator(".status-line").first.inner_text()).group(1))
    table = page.get_by_role("table", name="Attrition risk by employee")
    page.locator("#at-band").select_option("high")
    rows = table.locator("tbody tr")
    expect(rows.filter(has_not=page.get_by_text("High", exact=True))).to_have_count(0)
    expect(rows.first).to_be_visible()
    rows.first.get_by_role("button", name=re.compile("^Why .* has this score$")).click()
    drawer = page.get_by_role("dialog")
    expect(drawer.get_by_text("Chance of resigning within 6 months")).to_be_visible()
    expect(drawer.get_by_text("What moves this score")).to_be_visible()
    assert drawer.locator(".factor").count() >= 3
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)

    page.get_by_role("button", name="Retrain").click()
    _toast(page, "Attrition risk trained")
    expect(page.locator(".status-line").first).to_contain_text(f"Model version {version + 1}")
    _open(page, f"{AN}/models", "Models")
    history = page.get_by_role("table", name="Model versions")
    expect(history.get_by_role("row").filter(has_text="Attrition risk").filter(has_text="In use")).to_contain_text("Sunita Rao")
    expect(history.get_by_text("Earlier version").first).to_be_visible()
    assert errors == []


def test_forecast_utilization_and_costs(page):
    errors = _errors(page)
    login(page, "admin")
    _open(page, f"{AN}/forecast", "Forecast")
    rows = page.get_by_role("table", name="Forecast by month").locator("tbody tr")
    expect(rows).to_have_count(6)
    with page.expect_response(lambda r: "/analytics/forecast" in r.url and "months=12" in r.url):
        page.get_by_label("Months ahead").select_option("12")
    expect(rows).to_have_count(12)
    expect(page.get_by_role("table", name="Hiring needs by department")).to_contain_text("Engineering")

    _open(page, f"{AN}/utilization", "Utilization")
    expect(page.get_by_role("table", name="Utilization by department")).to_contain_text("Engineering")
    expect(page.get_by_role("table", name="Utilization by project")).to_contain_text("Phoenix Platform")
    expect(page.locator("[data-alerts] .alert-item").first).to_be_visible()

    _open(page, f"{AN}/costs", "Costs")
    expect(page.get_by_text("Draft payroll is left out")).to_be_visible()
    expect(page.get_by_role("table", name="Cost by month").first).to_be_visible()
    expect(page.get_by_role("table", name="Unusual payslips").locator("tbody tr").first).to_be_visible()
    people = page.get_by_role("table", name="Cost per employee").last
    expect(people.locator("tbody tr").first).to_contain_text("Rajesh Kapoor")  # sorted by total cost
    assert errors == []


def test_targets_and_settings(page):
    login(page, "hr")
    _open(page, f"{AN}/turnaround", "Turnaround")
    page.get_by_role("button", name="Set targets").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Approvals").fill("0")
    dialog.get_by_role("button", name="Save targets").click()
    expect(dialog.get_by_text("Enter at least half a day")).to_be_visible()
    dialog.get_by_label("Approvals").fill("1.5")
    dialog.get_by_role("button", name="Save targets").click()
    _toast(page, "Targets saved")
    row = page.get_by_role("table", name="Turnaround against target", exact=True).get_by_role("row").filter(has_text="Approvals")
    expect(row).to_contain_text("1.5 days")

    page.goto("/#/settings?tab=analytics")
    expect(page.get_by_role("tab", name="Analytics")).to_have_attribute("aria-selected", "true")
    page.get_by_label("Medium risk from (%)").fill("60")
    page.get_by_role("button", name="Save analytics settings").click()
    expect(page.get_by_text("The high risk threshold must be above the medium one.")).to_be_visible()
    page.get_by_label("Medium risk from (%)").fill("15")
    page.get_by_role("button", name="Save analytics settings").click()
    _toast(page, "Analytics settings saved")


def test_home_dashboard_shows_key_analytics(page):
    login(page, "hr")
    box = page.get_by_role("region", name="Key analytics")
    for label in ("Attrition", "Utilization", "Payroll cost", "Time to hire", "High attrition risk"):
        expect(box.get_by_role("link", name=re.compile(f"^{label}"))).to_be_visible()
    box.get_by_role("link", name="Open analytics").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Analytics")


def test_managers_and_employees_see_less(page):
    errors = _errors(page)
    login(page, "manager")
    box = page.get_by_role("region", name="Key analytics")
    expect(box.get_by_role("link", name=re.compile("^Utilization"))).to_be_visible()
    expect(box.get_by_text("High attrition risk")).to_have_count(0)
    expect(box.get_by_text("Payroll cost")).to_have_count(0)
    _open(page, AN, "Analytics")
    nav = page.get_by_role("navigation", name="Analytics")
    expect(nav.get_by_role("link")).to_have_text(["Overview", "Forecast", "Utilization", "Turnaround"])
    expect(page.get_by_text("Figures cover you and your reporting line.")).to_be_visible()
    expect(page.get_by_role("button", name="Export Excel")).to_have_count(0)
    for path in ("attrition", "costs", "models"):
        page.goto(f"{AN}/{path}")
        expect(page.get_by_text("Access denied")).to_be_visible()
    _open(page, f"{AN}/turnaround", "Turnaround")
    expect(page.get_by_role("table", name="Turnaround against target", exact=True)).not_to_contain_text("Grievances")
    expect(page.get_by_role("button", name="Set targets")).to_have_count(0)
    logout(page)
    login(page, "employee")
    expect(page.get_by_role("region", name="Key analytics")).to_have_count(0)
    expect(page.get_by_role("navigation", name="Main").get_by_role("link", name="Analytics")).to_have_count(0)
    page.goto(AN)
    expect(page.get_by_text("Access denied")).to_be_visible()
    assert errors == []


def test_every_screen_in_dark_mode(page):
    errors = _errors(page)
    login(page, "admin")
    page.get_by_role("button", name=re.compile("Change theme")).click()
    page.get_by_role("menuitem", name="Dark").click()
    for path, heading in SCREENS:
        _open(page, path, heading)
        assert page.evaluate("document.documentElement.dataset.theme") == "dark"
        background = page.evaluate("getComputedStyle(document.querySelector('#main .card')).backgroundColor")
        assert css_rgb(background) == (14, 22, 38), (path, background)  # --color-surface in dark mode (#0e1626)
        tick = page.evaluate("Object.values(window.Chart.instances).map((c) => c.options.plugins.legend.labels.color)")
        assert all(c == "#9cabc6" for c in tick), (path, tick)  # chart text follows the theme
    page.get_by_role("button", name=re.compile("Change theme")).click()
    page.get_by_role("menuitem", name="System").click()
    assert errors == []


def test_every_screen_at_phone_width(mobile_page):
    page = mobile_page
    errors = _errors(page)
    login(page, "admin")
    for path, heading in [*SCREENS, ("/#/settings?tab=analytics", "Settings")]:
        _open(page, path, heading)
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 1, (path, overflow)
    # tables become stacked cards with their column names
    _open(page, f"{AN}/utilization", "Utilization")
    cell = page.get_by_role("table", name="Utilization by department").locator("td").first
    assert cell.evaluate("(el) => getComputedStyle(el, '::before').content") == '"Department"'
    assert errors == []
