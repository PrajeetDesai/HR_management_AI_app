"""
Browser coverage for exit management.

- Resignation -> three approvals -> handover, interview, clearance -> settlement -> approval -> letters.
  Uses leaver@example.com, a login that only exists on the e2e server.
- Contractor documents, labour law and the exit policy.
- Every new screen in dark mode and at phone width; what employees and managers can't see.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import expect

from e2e.conftest import USERS, login, logout
from e2e.flows import approve, choose, clear_department, close_toasts, open_exit, toast

USERS.setdefault("leaver", "leaver@example.com")
EXITS = "/#/compliance-exit/exits"
SCREENS = [(EXITS, "Exits"), ("/#/compliance-exit/contractors", "Contractor documents"), ("/#/compliance-exit/labour-laws", "Labour law updates")]


@pytest.fixture
def pdf(tmp_path: Path) -> str:
    f = tmp_path / "handover.pdf"
    f.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF")
    return str(f)


def test_resignation_to_final_settlement(page, pdf):
    page.set_default_timeout(15000)
    # Resign
    login(page, "leaver")
    page.goto(EXITS)
    page.get_by_role("button", name="Resign").click()
    drawer = page.get_by_role("dialog")
    expect(drawer.get_by_text("60 days")).to_be_visible()
    drawer.get_by_label("Reason").fill("Higher studies")
    drawer.get_by_role("button", name="Submit resignation").click()
    toast(page, "Resignation submitted")
    expect(page.get_by_role("link", name=re.compile("Leela Menon")).get_by_text("Awaiting approval")).to_be_visible()
    logout(page)
    # Manager, skip-level (the CEO is the admin login) and HR accept it
    for role in ("manager", "admin", "hr"):
        approve(page, role, "Resignation: Leela Menon")
    # Handover with a document, and the exit interview
    open_exit(page, "leaver", "Leela Menon")
    expect(page.get_by_text("Serving notice", exact=True)).to_be_visible()
    page.get_by_role("tab", name="Knowledge transfer").click()
    page.get_by_role("button", name="Add item").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Title").fill("Deployment runbook")
    choose(drawer.get_by_label("Hand over to"), "Asha Patel")
    drawer.get_by_role("button", name="Save").click()
    toast(page, "Handover saved")
    close_toasts(page)  # it would cover the button below
    page.get_by_role("button", name="Edit Deployment runbook").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Attach a document").set_input_files(pdf)
    drawer.get_by_label("Status").select_option("done")
    drawer.get_by_role("button", name="Save").click()
    expect(page.get_by_role("button", name="handover.pdf")).to_be_visible()
    page.get_by_role("tab", name="Exit interview").click()
    page.get_by_label("Main reason for leaving").select_option("higher_studies")
    page.get_by_label("Manager (1-5)").select_option("4")
    page.get_by_role("button", name="Submit interview").click()
    expect(page.get_by_text("Answers are visible to HR and Admin only.").first).to_be_visible()
    expect(page.get_by_role("tab", name="Settlement")).to_have_count(0)
    logout(page)
    # The handover reaches its recipient
    login(page, "employee")
    page.goto(f"{EXITS}?tab=handovers")
    expect(page.get_by_text("Deployment runbook")).to_be_visible()
    logout(page)
    # The manager clears their department but sees no interview or settlement
    open_exit(page, "manager", "Leela Menon")
    expect(page.get_by_role("tab", name="Exit interview")).to_have_count(0)
    expect(page.get_by_role("tab", name="Settlement")).to_have_count(0)
    page.get_by_role("tab", name="Clearance").click()
    expect(page.get_by_role("button", name=re.compile("^Update "))).to_have_count(1)
    page.get_by_role("button", name="Update Manager").click()
    clear_department(page)
    logout(page)
    # HR: early release with the shortfall waived, clears the rest, settles
    open_exit(page, "hr", "Leela Menon")
    page.get_by_role("button", name="Change last day").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Last working day").fill(date.today().isoformat())
    dialog.get_by_label(re.compile("Waive the notice shortfall")).check()
    dialog.get_by_role("button", name="Save").click()
    toast(page, "Last working day saved")
    page.get_by_role("tab", name="Clearance").click()
    for dept in ("IT", "Finance", "Admin"):
        page.get_by_role("button", name=f"Update {dept}").click()
        clear_department(page, recovery="1500" if dept == "IT" else None)
    page.get_by_role("tab", name="Exit interview").click()
    expect(page.get_by_label("Main reason for leaving")).to_have_value("higher_studies")
    page.get_by_role("tab", name="Settlement").click()
    page.get_by_role("button", name="Calculate settlement").click()
    toast(page, "Settlement calculated")
    expect(page.get_by_text("Gratuity", exact=True)).to_be_visible()
    expect(page.get_by_text("IT recovery")).to_be_visible()
    expect(page.get_by_text("Notice period shortfall")).to_have_count(0)
    before = page.locator("[data-net]").inner_text()
    page.get_by_role("button", name="Add or edit lines").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Type").select_option("deduction")
    dialog.get_by_label("Description").fill("Income tax (TDS)")
    dialog.get_by_label(re.compile("Amount")).fill("1000")
    dialog.get_by_role("button", name="Save lines").click()
    expect(page.get_by_text("Income tax (TDS)")).to_be_visible()
    assert page.locator("[data-net]").inner_text() != before
    page.get_by_role("button", name="Send for approval").click()
    toast(page, "Settlement sent for approval")
    logout(page)
    for role in ("manager", "admin"):
        approve(page, role, "Full & final settlement: Leela Menon")
    # Letters
    open_exit(page, "hr", "Leela Menon")
    expect(page.get_by_text("Completed", exact=True)).to_be_visible()
    page.get_by_role("tab", name="Letters").click()
    for kind in ("relieving", "experience"):
        page.get_by_role("button", name=f"Generate {kind} letter").click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_label("Letter text")).to_have_value(re.compile("Leela"))
        dialog.get_by_role("button", name="Create PDF").click()
        expect(page.get_by_role("button", name=f"Download {kind} letter")).to_be_visible()
    page.get_by_role("tab", name="Settlement").click()
    page.get_by_role("button", name="Mark as paid").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Paid on").fill(date.today().isoformat())
    dialog.get_by_label("Payment reference").fill("NEFT 4411")
    dialog.get_by_role("button", name="Save").click()
    toast(page, "Marked as paid")
    logout(page)
    # The leaver sees the approved settlement and downloads the letter
    open_exit(page, "leaver", "Leela Menon")
    page.get_by_role("tab", name="Settlement").click()
    expect(page.locator("[data-net]")).to_be_visible()
    page.get_by_role("tab", name="Letters").click()
    with page.expect_download() as dl:
        page.get_by_role("button", name="Download relieving letter").click()
    assert dl.value.suggested_filename == "Relieving_letter_EMP8001.pdf"


def test_contractor_documents_and_labour_law(page, pdf):
    name = f"Vendor {uuid.uuid4().hex[:6]}"
    login(page, "hr")
    page.goto("/#/compliance-exit/contractors")
    page.get_by_role("button", name="Add contractor").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Name", exact=True).fill(name)
    drawer.get_by_role("button", name="Save").click()
    toast(page, "Contractor saved")
    page.get_by_role("button", name=f"Upload document for {name}").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Expiry date").fill((date.today() + timedelta(days=20)).isoformat())
    drawer.locator("input[type=file]").set_input_files(pdf)
    drawer.get_by_role("button", name="Upload").click()
    toast(page, "Document uploaded")
    card = page.locator("section.card").filter(has_text=name)
    expect(card.get_by_text("Expiring")).to_be_visible()
    expect(card.get_by_text("HR notified")).to_be_visible()
    page.goto("/#/notifications")
    expect(page.get_by_text(f"Contractor document expiring: {name}").first).to_be_visible()
    page.goto("/#/compliance-exit/labour-laws")
    page.get_by_role("button", name="Add update").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Title").fill(f"Law {name}")
    drawer.get_by_label("Effective from").fill((date.today() + timedelta(days=40)).isoformat())
    drawer.get_by_role("button", name="Save").click()
    expect(page.locator("li").filter(has_text=f"Law {name}").get_by_text("Upcoming")).to_be_visible()


def test_exit_policy_in_settings(page):
    login(page, "hr")
    page.goto("/#/settings")
    page.get_by_role("tab", name="Exit policy").click()
    expect(page.get_by_label("Notice (days)", exact=True)).to_have_value("60")
    page.get_by_label("Days in a month", exact=True).first.fill("0")
    page.get_by_role("button", name="Save exit policy").click()
    expect(page.get_by_label("Days in a month", exact=True).first).to_have_attribute("aria-invalid", "true")
    expect(page.get_by_text("Gratuity month days: Enter 1 or more.")).to_be_visible()
    page.get_by_label("Days in a month", exact=True).first.fill("26")
    page.get_by_role("button", name="Save exit policy").click()
    toast(page, "Exit policy saved")


def test_exit_screens_in_dark_mode(page):
    login(page, "hr")
    page.get_by_role("button", name=re.compile("change theme", re.I)).click()
    page.get_by_role("menuitem", name="Dark").click()
    for path, title in SCREENS:
        page.goto(path)
        expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
    page.goto(f"{EXITS}?tab=reasons")
    expect(page.get_by_role("heading", name="Main reason for leaving")).to_be_visible()
    bg = page.evaluate("getComputedStyle(document.querySelector('.card')).backgroundColor")
    assert sum(int(x) for x in re.findall(r"\d+", bg)[:3]) < 200, bg


def test_exit_screens_fit_phone_width(mobile_page):
    page = mobile_page
    login(page, "hr")
    fits = "document.documentElement.scrollWidth <= window.innerWidth + 2"
    for path, title in SCREENS:
        page.goto(path)
        expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
        page.wait_for_timeout(300)
        assert page.evaluate(fits), path
    page.goto(EXITS)
    page.locator("#ex-st").select_option("notice")
    page.locator("a.list-row-link").first.click()
    tabs = page.get_by_role("tab")
    expect(tabs.first).to_be_visible()
    for i in range(tabs.count()):
        tabs.nth(i).click()
        page.wait_for_timeout(300)
        assert page.evaluate(fits), tabs.nth(i).inner_text()


def test_employee_sees_only_the_exit_screen(page):
    login(page, "employee")
    for path in ("contractors", "labour-laws"):
        page.goto(f"/#/compliance-exit/{path}")
        expect(page.get_by_role("heading", name="Access denied")).to_be_visible()
    page.get_by_role("link", name="Exit", exact=True).click()
    expect(page.get_by_role("heading", name="Exits", exact=True)).to_be_visible()
    expect(page.get_by_role("tab", name="Reasons for leaving")).to_have_count(0)
    expect(page.get_by_role("button", name="Record an exit")).to_have_count(0)
