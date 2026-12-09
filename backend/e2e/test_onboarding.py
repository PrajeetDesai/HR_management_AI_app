"""
Browser coverage for Onboarding.

- "Joined" in Recruitment -> onboarding record -> every step done in the UI ->
  onboarding complete (documents with automatic checks, verification, technical
  validation, employee record + login, IT, project tagging, induction attendance).
- Onboarding screens in dark mode and at phone width.
"""
from __future__ import annotations

import re
import pytest
from playwright.sync_api import expect

from app.services.onboarding.verification import verhoeff_check_digit
from e2e.conftest import login
from e2e.flows import complete_onboarding, joiner_papers, toast

BASE = "34512378901"
AADHAAR = BASE + verhoeff_check_digit(BASE)
PAN = "AAAPS1234Q"  # 4th letter P (person), 5th = surname initial


@pytest.fixture
def id_documents(tmp_path):
    return joiner_papers(tmp_path, "Pooja Shah", AADHAAR, PAN, "20/05/1997")


def test_joined_candidate_completes_onboarding(page, id_documents):
    login(page, "hr")

    # ---- Recruitment: the candidate accepted the offer -> mark as joined ----------------------
    page.goto("/#/recruitment/candidates")
    page.get_by_role("searchbox", name="Search candidates").fill("Pooja Shah")
    page.get_by_role("link", name="Pooja Shah").click()
    page.get_by_role("button", name="Mark as joined").click()
    toast(page, "Moved to Joined")

    # ---- The onboarding record was created automatically: every step of it ---------------------
    code, _ = complete_onboarding(page, "Pooja Shah", aadhaar=AADHAAR, pan=PAN, born="1997-05-20", papers=id_documents, email="pooja.shah@corp.example.com")

    # The employee master record exists with the generated code
    page.goto("/#/employees")
    page.get_by_role("searchbox").first.fill("Pooja")
    expect(page.get_by_text(code)).to_be_visible()


def test_employee_code_format_in_settings(page):
    login(page, "admin")
    page.goto("/#/settings")
    page.get_by_role("tab", name="Employee codes").click()
    page.get_by_label("Prefix").fill("GH")
    page.get_by_label("Year").select_option("YY")
    expect(page.get_by_text(re.compile(r"^GH-\d{2}-0001$"))).to_be_visible()
    page.get_by_role("button", name="Save format").click()
    toast(page, "Employee code format saved")
    # Put the default back so other tests see EMP-YYYY-NNNN
    page.get_by_label("Prefix").fill("EMP")
    page.get_by_label("Year").select_option("YYYY")
    page.get_by_role("button", name="Save format").click()
    toast(page, "Employee code format saved")


SCREENS = [("/#/onboarding", "Onboarding"), ("/#/onboarding/induction", "Induction")]


def test_onboarding_screens_in_dark_mode(page):
    login(page, "hr")
    page.get_by_role("button", name=re.compile("change theme", re.I)).click()
    page.get_by_role("menuitem", name="Dark").click()
    for path, title in SCREENS:
        page.goto(path)
        expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
    page.goto("/#/onboarding")
    page.get_by_role("link", name="Arjun Menon").click()
    expect(page.get_by_role("heading", name="Arjun Menon", exact=True)).to_be_visible()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    bg = page.evaluate("getComputedStyle(document.querySelector('.card')).backgroundColor")
    r, g, b = (int(x) for x in re.findall(r"\d+", bg)[:3])
    assert r + g + b < 200, bg


def test_onboarding_screens_fit_mobile_width(mobile_page):
    login(mobile_page, "hr")
    for path, title in SCREENS:
        mobile_page.goto(path)
        expect(mobile_page.get_by_role("heading", name=title, exact=True)).to_be_visible()
        mobile_page.wait_for_timeout(300)
        assert mobile_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2"), path
    mobile_page.goto("/#/onboarding")
    mobile_page.get_by_role("link", name="Arjun Menon").click()
    expect(mobile_page.get_by_role("heading", name="Arjun Menon", exact=True)).to_be_visible()
    for tab in ("Documents", "Verification", "Employee record", "IT", "Project", "Induction", "Complete"):
        mobile_page.get_by_role("tab", name=tab).click()
        mobile_page.wait_for_timeout(200)
        assert mobile_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2"), tab


def test_manager_has_read_only_onboarding_and_employee_none(page):
    login(page, "manager")
    page.goto("/#/onboarding")
    expect(page.get_by_role("heading", name="Onboarding", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Add joiner")).to_have_count(0)
    page.get_by_role("button", name="Account menu").click()
    page.get_by_role("menuitem", name="Sign out").click()
    login(page, "employee")
    page.goto("/#/onboarding")
    expect(page.get_by_role("heading", name="Access denied")).to_be_visible()
