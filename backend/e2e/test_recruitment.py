"""
Browser coverage for the Recruitment module.

- The full hiring flow across roles: requisition -> approval -> candidate ->
  shortlist -> interview (clash check, invite) -> feedback -> offer ->
  offer approval -> send -> acceptance -> Joined.
- Pipeline moves with the keyboard and drag-and-drop (saved through the API),
  the rejection reason dialog and the "Joined needs an accepted offer" rule.
- Every recruitment screen in dark mode and at phone width.
"""
from __future__ import annotations

import re
import time

from playwright.sync_api import expect

from e2e.conftest import login, logout
from e2e.flows import approve_link, panel, toast

SCREENS = [("/#/recruitment", "Jobs"), ("/#/recruitment/candidates", "Candidates"),
           ("/#/recruitment/pipeline", "Hiring pipeline"), ("/#/recruitment/vendors", "Recruitment vendors")]


def test_full_hiring_flow(page):
    stamp = int(time.time())
    title = f"E2E Data Analyst {stamp}"
    cand_name = f"E2E Candidate {stamp}"

    # ---- 1. HR raises a requisition with a drafted JD ---------------------------------
    login(page, "hr")
    page.goto("/#/recruitment")
    page.get_by_role("button", name="New requisition").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Role title").fill(title)
    drawer.get_by_label("Hiring manager").select_option(label="Vikram Mehta")
    drawer.get_by_label("Location").fill("Pune")
    drawer.get_by_label("Minimum experience (years)").fill("2")
    drawer.get_by_label("Budget from (₹ per year)").fill("800000")
    drawer.get_by_label("Budget to (₹ per year)").fill("1200000")
    skills = drawer.get_by_label("Must-have skills")
    for skill in ("Python", "SQL"):
        skills.fill(skill)
        skills.press("Enter")
    drawer.get_by_role("button", name="Draft job description").click()
    expect(drawer.get_by_label("Job description")).to_have_value(re.compile(re.escape(title)))
    expect(drawer.get_by_text(re.compile("Template draft|AI draft"))).to_be_visible()
    drawer.get_by_role("button", name="Create requisition").click()
    toast(page, "Requisition created")
    expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
    job_id = re.search(r"/jobs/(\d+)", page.url).group(1)

    page.get_by_role("button", name="Submit for approval").click()
    toast(page, "Sent for approval")
    expect(page.get_by_text("Waiting for approval")).to_be_visible()
    approval = page.get_by_role("link", name="View approval").get_attribute("href")
    logout(page)

    # ---- 2. Admin approves (overrides the HR step: HR can't approve its own request) ----
    login(page, "admin")
    approve_link(page, approval, times=2)
    logout(page)

    # ---- 3. HR adds a candidate straight into the job ------------------------------------
    login(page, "hr")
    page.goto(f"/#/recruitment/jobs/{job_id}")
    expect(page.locator(".badge").filter(has_text="Open").first).to_be_visible()
    page.goto("/#/recruitment/candidates")
    page.get_by_role("button", name="Add candidate").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Full name").fill(cand_name)
    drawer.get_by_label("Email").fill(f"e2e.{stamp}@example.com")
    drawer.get_by_label("Current title").fill("Data Analyst")
    drawer.get_by_label("Location").fill("Pune")
    drawer.get_by_label("Total experience (years)").fill("4")
    drawer.get_by_label("Expected CTC (₹ per year)").fill("1000000")
    tags = drawer.get_by_label("Skills", exact=True)
    for skill in ("Python", "SQL", "Power BI"):
        tags.fill(skill)
        tags.press("Enter")
    drawer.get_by_label("Add to job").select_option(value=job_id)
    drawer.get_by_label(re.compile("agreed to us storing")).check()
    drawer.get_by_role("button", name="Add candidate").click()
    toast(page, "Candidate added")
    expect(page.get_by_role("heading", name=cand_name, exact=True)).to_be_visible()
    cand_url = page.url.split("#", 1)[1]
    app_card = page.locator("article").filter(has_text=title)
    expect(app_card.get_by_role("meter")).to_be_visible()  # scored against the JD on entry

    # ---- 4. Shortlist (a human click) and schedule an interview ----------------------------
    app_card.get_by_role("button", name="Shortlist").click()
    toast(page, "Moved to Screened")
    page.locator("article").filter(has_text=title).get_by_role("button", name="Schedule interview").click()
    modal = page.get_by_role("dialog")
    modal.get_by_role("checkbox", name=re.compile("Vikram Mehta")).check()
    modal.get_by_role("button", name="Suggest free slots").click()
    modal.locator("[data-slot]").first.click()
    modal.get_by_role("button", name="Check availability").click()
    expect(modal.get_by_text(re.compile("^Free at"))).to_be_visible()
    modal.get_by_role("button", name="Schedule interview").click()
    toast(page, "Interview scheduled")

    # ---- 5. Interview feedback ------------------------------------------------------------
    page.get_by_role("tab", name="Interviews").click()
    page.get_by_role("button", name="Give feedback").click()
    modal = page.get_by_role("dialog")
    for area, score in (("Technical skills", 4), ("Communication", 5), ("Problem solving", 4)):
        modal.get_by_role("group", name=area).locator(f"label[title='{score} of 5']").click()
    modal.get_by_label("Recommendation").select_option("strong_yes")
    modal.get_by_label("Comments").fill("Solid SQL, clear communicator.")
    modal.get_by_role("button", name="Submit feedback").click()
    toast(page, "Feedback saved")
    expect(page.get_by_text("Solid SQL, clear communicator.")).to_be_visible()

    # ---- 6. Offer: draft, then submit for approval -----------------------------------------
    page.get_by_role("tab", name="Applications").click()
    page.locator("article").filter(has_text=title).get_by_role("button", name="Make offer").click()
    modal = page.get_by_role("dialog")
    expect(modal.get_by_label("Offer letter")).to_have_value(re.compile("candidate_first_name"))
    modal.get_by_role("button", name="Create offer").click()
    toast(page, "Offer created")
    expect(page.get_by_role("tab", name="Offers")).to_have_attribute("aria-selected", "true")
    expect(page.get_by_role("button", name="Email offer to candidate")).to_have_count(0)  # not before approval
    page.get_by_role("button", name="Submit for approval").click()
    page.get_by_role("dialog").get_by_role("button", name="Submit for approval").click()
    toast(page, "Sent for approval")
    offer_approval = page.get_by_role("link", name="View approval").get_attribute("href")
    logout(page)

    # ---- 7. Hiring manager, then admin, approve the offer -----------------------------------
    login(page, "manager")
    approve_link(page, offer_approval, final=False)
    logout(page)
    login(page, "admin")
    approve_link(page, offer_approval)
    logout(page)

    # ---- 8. HR sends the letter, records acceptance and marks the candidate as joined -------------
    login(page, "hr")
    page.goto(f"/#{cand_url}?tab=offers")
    expect(page.locator(".badge").filter(has_text="Approved").first).to_be_visible()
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
    page.get_by_role("tab", name="Applications").click()
    expect(page.locator("article").filter(has_text=title).locator(".badge").filter(has_text="Joined").first).to_be_visible()
    page.get_by_role("tab", name="Documents").click()
    expect(panel(page).get_by_text(re.compile(r"offer.*\.pdf", re.I)).first).to_be_visible()  # letter saved to the candidate
    page.get_by_role("tab", name="Emails").click()
    expect(panel(page).get_by_text(re.compile("Offer of employment")).first).to_be_visible()


def test_pipeline_moves_save_and_enforce_rules(page):
    login(page, "hr")
    page.goto("/#/recruitment/pipeline")
    col = lambda name: page.locator(f"section[data-col='{name}']")  # noqa: E731

    # Keyboard: Space to pick up, arrow right, Space to drop -> saved with history
    card = col("applied").locator("[data-card]").first
    name = card.get_attribute("data-card")
    card.focus()
    page.keyboard.press("Space")
    page.keyboard.press("ArrowRight")
    page.keyboard.press("Space")
    toast(page, "Moved to Screened")
    page.reload()
    expect(col("screened").locator(f"[data-card='{name}']")).to_be_visible()

    # "Joined" is refused without an accepted offer - the card snaps back
    offer_card = col("offer").locator("[data-card]").filter(has_not_text="Offer accepted").first
    offer_name = offer_card.get_attribute("data-card")
    offer_card.focus()
    page.keyboard.press("Space")
    page.keyboard.press("ArrowRight")
    page.keyboard.press("Space")
    toast(page, "Accepted offer required")
    expect(col("offer").locator(f"[data-card='{offer_name}']")).to_be_visible()

    # Drag and drop between columns saves too
    dragged = col("applied").locator("[data-card]").first
    dragged_name = dragged.get_attribute("data-card")
    dragged.drag_to(col("screened").locator(".kanban-head"))  # header: always in view
    toast(page, "Moved to Screened")
    expect(col("screened").locator(f"[data-card='{dragged_name}']")).to_be_visible()

    # Rejecting asks for a reason (a human decision) and is recorded
    victim = col("applied").locator("[data-card]").first
    victim_id, victim_name = victim.get_attribute("data-card"), victim.locator(".bold").first.inner_text()
    victim.focus()
    page.keyboard.press("Space")
    for _ in range(5):  # Applied -> ... -> Rejected
        page.keyboard.press("ArrowRight")
    page.keyboard.press("Space")
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("heading", name=f"Reject {victim_name}?")).to_be_visible()
    dialog.get_by_role("button", name="Reject candidate").click()
    expect(dialog.locator(".field-error").filter(has_text="Choose a reason")).to_be_visible()
    dialog.get_by_label("Reason").select_option("Notice period too long")
    dialog.get_by_role("button", name="Reject candidate").click()
    toast(page, "Candidate rejected")
    page.reload()
    expect(col("rejected").locator(f"[data-card='{victim_id}']")).to_be_visible()


def test_screening_matching_and_comparison(page):
    login(page, "hr")
    page.goto("/#/recruitment")
    page.get_by_role("link", name="Senior Python Developer").click()
    page.get_by_role("button", name="Screen & rank").click()
    toast(page, "Applicants screened")
    meters = page.locator(".applicant [role=meter]")
    expect(meters.first).to_be_visible()
    values = [int(m.get_attribute("aria-valuenow")) for m in meters.all()]
    assert values == sorted(values, reverse=True), values  # ranked by match %
    boxes = page.locator("[data-pick]")
    boxes.nth(0).check()
    boxes.nth(1).check()
    page.get_by_role("button", name=re.compile("Compare selected")).click()
    modal = page.get_by_role("dialog")
    expect(modal.get_by_role("heading", name="Compare candidates")).to_be_visible()
    expect(modal.get_by_role("rowheader", name="Expected salary")).to_be_visible()
    expect(modal.locator("td.best").first).to_be_visible()
    page.keyboard.press("Escape")
    page.get_by_role("tab", name="Find candidates").click()
    expect(panel(page).locator("[data-pick]").first).to_be_visible()


def test_recruitment_screen_navigation_and_job_creation(page):
    console_errors: list[str] = []
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    login(page, "hr")
    page.goto("/#/recruitment")
    expect(page.get_by_role("heading", name="Jobs", exact=True)).to_be_visible()
    expect(page.get_by_role("list", name="Hiring funnel")).to_be_visible()
    page.goto("/#/recruitment/candidates")
    expect(page.get_by_role("heading", name="Candidates", exact=True)).to_be_visible()
    page.get_by_role("searchbox", name="Search candidates").fill("Ananya Iyer")
    page.get_by_role("row", name=re.compile("Ananya Iyer")).click()
    expect(page.get_by_role("heading", name="Ananya Iyer", exact=True)).to_be_visible()
    for tab in ("Profile", "Interviews", "Offers", "Documents", "Emails", "Applications"):
        page.get_by_role("tab", name=tab).click()
    page.goto("/#/recruitment/vendors")
    expect(page.get_by_role("heading", name="Recruitment vendors", exact=True)).to_be_visible()
    page.locator("[data-open]").first.click()
    drawer = page.get_by_role("dialog")
    for tab in ("Contacts", "Candidates", "Notes"):
        drawer.get_by_role("tab", name=re.compile(tab)).click()
    drawer.get_by_label("Add a note").fill("Agreed a 60-day replacement guarantee.")
    drawer.get_by_role("button", name="Add note").click()
    toast(page, "Note added")
    expect(drawer.get_by_text("Agreed a 60-day replacement guarantee.")).to_be_visible()
    assert not console_errors, console_errors


def test_manager_sees_recruitment_read_only_and_employee_has_no_access(page):
    login(page, "manager")
    page.goto("/#/recruitment/pipeline")
    expect(page.get_by_role("heading", name="Hiring pipeline", exact=True)).to_be_visible()
    expect(page.locator(".kanban.readonly")).to_be_visible()  # managers can view but not move
    page.goto("/#/recruitment/candidates")
    expect(page.get_by_role("button", name="Skills list")).to_have_count(0)  # needs the update permission
    logout(page)
    login(page, "employee")
    expect(page.get_by_role("navigation", name="Main").get_by_role("link", name="Recruitment", exact=True)).to_have_count(0)
    page.goto("/#/recruitment")
    expect(page.get_by_role("heading", name="Access denied")).to_be_visible()


def test_recruitment_screens_fit_mobile_width(mobile_page):
    login(mobile_page, "hr")
    for path, title in SCREENS:
        mobile_page.goto(path)
        expect(mobile_page.get_by_role("heading", name=title, exact=True)).to_be_visible()
        mobile_page.wait_for_timeout(300)
        assert mobile_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2"), path
    mobile_page.goto("/#/recruitment")
    mobile_page.get_by_role("link", name="Senior Python Developer").click()
    expect(mobile_page.get_by_role("heading", name="Senior Python Developer", exact=True)).to_be_visible()
    assert mobile_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
    mobile_page.goto("/#/recruitment/candidates")
    mobile_page.get_by_role("searchbox", name="Search candidates").fill("Ananya")
    mobile_page.get_by_role("link", name="Ananya Iyer").click()
    expect(mobile_page.get_by_role("heading", name="Ananya Iyer", exact=True)).to_be_visible()
    assert mobile_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")


def test_recruitment_screens_render_in_dark_mode(page):
    login(page, "hr")
    page.get_by_role("button", name=re.compile("change theme", re.I)).click()
    page.get_by_role("menuitem", name="Dark").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    for path, title in SCREENS:
        page.goto(path)
        expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    # Surfaces really are dark (not just the attribute)
    page.locator(".vendor-card").first.wait_for()
    bg = page.evaluate("getComputedStyle(document.querySelector('.vendor-card')).backgroundColor")
    r, g, b = (int(x) for x in re.findall(r"\d+", bg)[:3])
    assert r + g + b < 200, bg
