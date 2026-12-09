"""Steps that several browser tests share."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

from playwright.sync_api import Page, expect

from e2e.conftest import login, logout


def toast(page: Page, text: str) -> None:
    expect(page.locator("#toasts").get_by_text(text).first).to_be_visible()


def close_toasts(page: Page) -> None:
    """Close the notices in the corner. One can cover the next button, and it stays open while the pointer is over it.
    Clicked from script, so the keyboard focus stays where it is."""
    page.evaluate("() => document.querySelectorAll('#toasts [aria-label=\"Dismiss notification\"]').forEach((b) => b.click())")


def choose(select, text: str) -> None:
    """Choose the first option that contains `text` (people are listed as "Name (code)")."""
    option = select.locator("option").filter(has_text=text).first
    expect(option).to_be_attached()
    select.select_option(value=option.get_attribute("value"))


def panel(page: Page):
    """The visible tab panel (hidden panels stay in the DOM)."""
    return page.locator("[role=tabpanel]:not([hidden])")


def make_pdf(path: Path, lines: list[str]) -> str:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for line in lines:
        pdf.cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
    pdf.output(str(path))
    return str(path)


def joiner_papers(folder: Path, name: str, aadhaar: str, pan: str, born: str) -> dict[str, str]:
    """The documents HR asks a joiner for, as PDFs with text. `born` is DD/MM/YYYY."""
    return {
        "aadhaar": make_pdf(folder / "aadhaar.pdf", ["Government of India", name, f"DOB: {born}", f"{aadhaar[:4]} {aadhaar[4:8]} {aadhaar[8:]}"]),
        "pan": make_pdf(folder / "pan.pdf", ["INCOME TAX DEPARTMENT", name.upper(), "Permanent Account Number", pan, born]),
        "education_certificate": make_pdf(folder / "degree.pdf", ["University of Mumbai", "This is to certify that", name, "Bachelor of Commerce"]),
        "experience_letter": make_pdf(folder / "relieving.pdf", ["Quess Corp", "Relieving letter", f"{name} worked with us as an associate."]),
    }


def approve_link(page: Page, href: str, times: int = 1, final: bool = True) -> None:
    """Open an approval request by its link and approve its current step(s)."""
    page.goto("/" + href)
    drawer = page.get_by_role("dialog")
    for _ in range(times):
        drawer.get_by_role("button", name="Approve").click()
        toast(page, "Approved")
    expect(drawer.locator(".badge").filter(has_text="Approved" if final else "Pending").first).to_be_visible()
    page.keyboard.press("Escape")


def approve(page: Page, role: str, title: str) -> None:
    """Sign in, approve one request from the inbox, sign out."""
    login(page, role)
    page.goto("/#/approvals")
    page.get_by_role("link", name=re.compile(rf"Open request: {title}")).first.click()
    page.get_by_role("dialog").get_by_role("button", name="Approve").click()
    toast(page, "Approved")
    page.keyboard.press("Escape")
    logout(page)


def add_tags(box, *values: str) -> None:
    for value in values:
        box.fill(value)
        box.press("Enter")


def hire(page: Page, title: str, name: str, email: str, *, ctc: int = 1_000_000) -> None:
    """Requisition -> approval -> candidate -> offer -> approvals -> accepted -> Joined. Ends signed out."""
    login(page, "hr")
    page.goto("/#/recruitment")
    page.get_by_role("button", name="New requisition").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Role title").fill(title)
    choose(drawer.get_by_label("Hiring manager"), "Vikram Mehta")
    drawer.get_by_label("Location").fill("Pune")
    drawer.get_by_label("Minimum experience (years)").fill("2")
    drawer.get_by_label("Budget from (₹ per year)").fill("800000")
    drawer.get_by_label("Budget to (₹ per year)").fill("1200000")
    add_tags(drawer.get_by_label("Must-have skills"), "Python", "SQL")
    drawer.get_by_role("button", name="Draft job description").click()
    expect(drawer.get_by_label("Job description")).to_have_value(re.compile(re.escape(title)))
    drawer.get_by_role("button", name="Create requisition").click()
    toast(page, "Requisition created")
    expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
    job_id = re.search(r"/jobs/(\d+)", page.url).group(1)
    page.get_by_role("button", name="Submit for approval").click()
    toast(page, "Sent for approval")
    requisition = page.get_by_role("link", name="View approval").get_attribute("href")
    logout(page)

    login(page, "admin")
    approve_link(page, requisition, times=2)
    logout(page)

    login(page, "hr")
    page.goto("/#/recruitment/candidates")
    page.get_by_role("button", name="Add candidate").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Full name").fill(name)
    drawer.get_by_label("Email").fill(email)
    drawer.get_by_label("Current title").fill("Analyst")
    drawer.get_by_label("Location").fill("Pune")
    drawer.get_by_label("Total experience (years)").fill("4")
    drawer.get_by_label("Expected CTC (₹ per year)").fill(str(ctc))
    add_tags(drawer.get_by_label("Skills", exact=True), "Python", "SQL")
    drawer.get_by_label("Add to job").select_option(value=job_id)
    drawer.get_by_label(re.compile("agreed to us storing")).check()
    drawer.get_by_role("button", name="Add candidate").click()
    toast(page, "Candidate added")
    expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()
    profile = page.url.split("#", 1)[1]
    card = page.locator("article").filter(has_text=title)
    card.get_by_role("button", name="Shortlist").click()
    toast(page, "Moved to Screened")
    page.locator("article").filter(has_text=title).get_by_role("button", name="Make offer").click()
    page.get_by_role("dialog").get_by_role("button", name="Create offer").click()
    toast(page, "Offer created")
    page.get_by_role("button", name="Submit for approval").click()
    page.get_by_role("dialog").get_by_role("button", name="Submit for approval").click()
    toast(page, "Sent for approval")
    offer = page.get_by_role("link", name="View approval").get_attribute("href")
    logout(page)

    login(page, "manager")
    approve_link(page, offer, final=False)
    logout(page)
    login(page, "admin")
    approve_link(page, offer)
    logout(page)

    login(page, "hr")
    page.goto(f"/#{profile}?tab=offers")
    page.get_by_role("button", name="Email offer to candidate").click()
    page.get_by_role("dialog").get_by_role("button", name="Send offer").click()
    toast(page, "Offer emailed")
    page.get_by_role("button", name="Record response").click()
    modal = page.get_by_role("dialog")
    modal.get_by_label("Accepted the offer").check()
    modal.get_by_role("button", name="Save response").click()
    toast(page, "Offer accepted")
    page.get_by_role("button", name="Mark as joined").click()
    toast(page, "Moved to Joined")
    logout(page)


def complete_onboarding(page: Page, name: str, *, aadhaar: str, pan: str, born: str, papers: dict[str, str], email: str,
                        joined: str | None = None, designation: str | None = None) -> tuple[str, str]:
    """Every onboarding step in the pages, signed in as HR. `born` and `joined` are ISO dates. Returns the employee code and the temporary password."""
    page.goto("/#/onboarding")
    page.get_by_role("link", name=name).click()
    expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()
    expect(page.get_by_role("progressbar", name="Onboarding progress")).to_have_attribute("aria-valuenow", "0")
    joiner_url = page.url.split("#", 1)[1].split("?")[0]

    # ---- Details to match, then documents with automatic checks -----------------------------------
    page.get_by_role("button", name="Edit details").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Date of birth").fill(born)
    drawer.get_by_label("Aadhaar number").fill(aadhaar)
    drawer.get_by_label("PAN").fill(pan)
    if joined:
        drawer.get_by_label("Joining date").fill(joined)
    drawer.get_by_role("button", name="Save details").click()
    toast(page, "Details saved")
    page.get_by_role("tab", name="Documents").click()
    for doc_type, path in papers.items():
        page.get_by_label("Document type").select_option(doc_type)
        with page.expect_response(lambda r: "/onboarding/" in r.url and r.request.method == "GET" and "documents" not in r.url):
            page.locator("[data-upload] input[type=file]").set_input_files(path)  # upload, then the joiner reloads
    expect(panel(page).get_by_text("Aadhaar number:", exact=False).first).to_be_visible()
    expect(panel(page).get_by_text(re.compile(r"XXXX XXXX \d{4} matches and passes the checksum"))).to_be_visible()
    expect(panel(page).get_by_text(aadhaar)).to_have_count(0)  # ID numbers never shown in full
    for label in ("Aadhaar card", "PAN card", "Education certificate", "Experience / relieving letter"):
        with page.expect_response(lambda r: r.url.endswith("/review")):
            page.get_by_role("button", name=f"Verify {label}").click()
        expect(page.get_by_role("button", name=f"Verify {label}")).to_have_count(0)

    # ---- Technical validation ---------------------------------------------------------------------
    page.get_by_role("tab", name="Verification").click()
    for item in ("Skills assessment reviewed", "Previous project work discussed", "Tools and tech stack walkthrough",
                 "Development environment / role tools set up"):
        with page.expect_response(lambda r: "/onboarding/tasks/" in r.url):
            page.get_by_label(f"Status of {item}").select_option("done")
        expect(page.get_by_label(f"Status of {item}")).to_have_value("done")
    page.get_by_label("Result").select_option("passed")
    page.get_by_label("Remarks").fill("Fundamentals verified.")
    page.get_by_role("button", name="Save technical validation").click()
    toast(page, "Technical validation saved")

    # ---- Employee record + login ------------------------------------------------------------------
    page.get_by_role("tab", name="Employee record").click()
    code = page.get_by_label("Employee code").input_value()
    assert re.fullmatch(r"EMP-\d{4}-\d{4}", code), code
    page.get_by_label("Work email").fill(email)
    if designation:
        choose(panel(page).get_by_label("Designation"), designation)
    page.get_by_role("button", name="Create employee record").click()
    modal = page.get_by_role("dialog")
    expect(modal.get_by_role("heading", name="HRMS login created")).to_be_visible()
    expect(modal.locator(".secret")).to_have_text(re.compile(r"\S{12,}"))  # shown once: e2e has email switched off
    password = modal.locator(".secret").inner_text()
    modal.get_by_role("button", name="Done").click()
    expect(page.get_by_role("link", name=code)).to_be_visible()

    # ---- IT and project tagging ---------------------------------------------------------------------
    page.get_by_role("tab", name="IT").click()
    for item in ("Laptop issued", "Company email ID created", "System access (VPN, HRMS, project tools)", "ID and access card"):
        with page.expect_response(lambda r: "/onboarding/tasks/" in r.url):
            page.get_by_label(f"Status of {item}").select_option("done")
        expect(page.get_by_label(f"Status of {item}")).to_have_value("done")
    page.get_by_role("tab", name="Project").click()
    page.get_by_role("combobox", name="Project", exact=True).select_option(label="Internal")
    choose(panel(page).get_by_label("Reporting manager", exact=True), "Vikram Mehta")
    page.get_by_role("button", name="Save assignment").click()
    toast(page, "Assignment saved")

    # ---- Induction: schedule a session that started an hour ago, mark attendance -------------------------
    page.goto("/#/onboarding/induction")
    page.get_by_role("button", name="Schedule session").first.click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Title").fill(f"Welcome session for {name}")
    drawer.get_by_label("Start").fill((datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"))
    drawer.get_by_role("checkbox", name=re.compile(name)).check()
    drawer.get_by_role("button", name="Schedule session").click()
    toast(page, "Session scheduled")
    page.get_by_role("checkbox", name="Show past sessions").check()
    page.get_by_role("button", name=f"Mark {name} present").click()
    toast(page, "Attendance saved")

    # ---- Complete -----------------------------------------------------------------------------------------
    page.goto(f"/#{joiner_url}")
    page.get_by_role("button", name="Mark onboarding complete").first.click()
    page.get_by_role("dialog").get_by_role("button", name="Mark complete").click()
    toast(page, "Onboarding complete")
    expect(page.locator(".badge").filter(has_text="Completed").first).to_be_visible()
    expect(page.get_by_role("progressbar", name="Onboarding progress")).to_have_attribute("aria-valuenow", "100")
    return code, password


def clear_department(page: Page, recovery: str | None = None) -> None:
    drawer = page.get_by_role("dialog")
    boxes = drawer.locator(".checklist input")
    expect(boxes.first).to_be_visible()
    for i in range(boxes.count()):
        boxes.nth(i).check()
    if recovery:
        drawer.get_by_label("Recovery amount (₹)").fill(recovery)
    drawer.get_by_role("button", name="Mark cleared").click()
    expect(page.get_by_role("dialog")).to_have_count(0)


def open_exit(page: Page, role: str, name: str) -> None:
    login(page, role)
    page.goto("/#/compliance-exit/exits")
    page.get_by_role("link", name=re.compile(name)).first.click()
    expect(page.get_by_role("tab", name="Timeline")).to_be_visible()
