"""
Offer letters: editable template -> rendered text -> PDF (fpdf2).

The template uses placeholders such as {candidate_name} and {annual_ctc}.
HR can edit the default template and each offer's text before submitting
it for approval. Once submitted, the text is locked so the PDF that is
emailed is exactly what was approved.
"""
from __future__ import annotations

import io
from datetime import date

from fpdf import FPDF
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.recruitment import CandidateDocument, Offer, OfferTemplate
from app.services import documents
from app.services.recruitment.texts import fill

PLACEHOLDERS = {
    "candidate_name": "Candidate's full name", "candidate_first_name": "Candidate's first name",
    "designation": "Offered designation", "job_title": "Job title", "department": "Department",
    "annual_ctc": "Annual CTC (formatted)", "joining_date": "Joining date", "offer_expiry": "Offer valid until",
    "location": "Work location", "company": "Company name", "hr_name": "Name of the HR sender", "today": "Today's date",
}

DEFAULT_TEMPLATE = """Dear {candidate_first_name},

We are delighted to offer you the position of {designation} in the {department} team at {company}. We were impressed by your experience and believe you will be a great addition to the team.

Your annual cost to company (CTC) will be {annual_ctc}. The detailed salary break-up, benefits and policies will be shared with your appointment letter.

Your expected date of joining is {joining_date} and your place of work will be {location}. This offer is valid until {offer_expiry}; please confirm your acceptance by replying to this email before that date.

This offer is subject to satisfactory reference checks and verification of the documents you have submitted.

We look forward to welcoming you to {company}.

Warm regards,
{hr_name}
Human Resources, {company}"""


def inr(amount: int | float | None) -> str:
    """Indian digit grouping: 1250000 -> 'INR 12,50,000'."""
    if amount is None:
        return "-"
    n = str(int(round(amount)))
    head, tail = n[:-3], n[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return "INR " + ",".join([*groups, tail]) if groups else f"INR {tail}"


def fmt_date(d: date | None) -> str:
    return d.strftime("%d %B %Y") if d else "-"


def default_template(db: Session) -> OfferTemplate:
    tpl = db.scalar(select(OfferTemplate).where(OfferTemplate.is_default.is_(True)))
    if tpl is None:
        tpl = OfferTemplate(name="Standard offer", body=DEFAULT_TEMPLATE, is_default=True)
        db.add(tpl)
        db.flush()
    return tpl


def context_for(offer: Offer, hr_name: str) -> dict:
    app = offer.application
    cand, job = app.candidate, app.job
    return {
        "candidate_name": cand.full_name, "candidate_first_name": cand.full_name.split()[0],
        "designation": offer.designation, "job_title": job.title,
        "department": job.department.name if job.department else "our",
        "annual_ctc": inr(offer.annual_ctc), "joining_date": fmt_date(offer.joining_date),
        "offer_expiry": fmt_date(offer.expires_on), "location": job.location or settings.company_address,
        "company": settings.company_name, "hr_name": hr_name, "today": fmt_date(date.today()),
    }


def render_text(offer: Offer, hr_name: str) -> str:
    return fill(offer.body, context_for(offer, hr_name))


def _latin1(text: str) -> str:
    """The built-in PDF fonts are Latin-1 only; map common Unicode characters."""
    table = {"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"',
             "•": "-", "₹": "INR ", "…": "...", " ": " "}
    for k, v in table.items():
        text = text.replace(k, v)
    return text.encode("latin-1", "replace").decode("latin-1")


def build_pdf(offer: Offer, hr_name: str) -> bytes:
    ctx = context_for(offer, hr_name)
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.set_margins(20, 18, 20)
    pdf.add_page()
    pdf.set_title(_latin1(f"Offer letter - {ctx['candidate_name']}"))
    pdf.set_author(_latin1(settings.company_name))
    # Letterhead
    pdf.set_font("Helvetica", "B", 16)
    pdf.set_text_color(6, 95, 70)
    pdf.cell(0, 9, _latin1(settings.company_name), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(75, 97, 87)
    pdf.cell(0, 5, _latin1(settings.company_address), new_x="LMARGIN", new_y="NEXT")
    pdf.set_draw_color(205, 219, 211)
    pdf.line(20, pdf.get_y() + 3, 190, pdf.get_y() + 3)
    pdf.ln(8)
    pdf.set_text_color(15, 42, 33)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, _latin1(f"Date: {ctx['today']}"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, _latin1(f"Ref: OFFER/{offer.application.job.code}/{offer.id}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.cell(0, 6, _latin1(ctx["candidate_name"]), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, _latin1(f"Offer of employment - {ctx['designation']}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    # Summary table
    pdf.set_font("Helvetica", "", 10)
    pdf.set_fill_color(236, 245, 240)
    for label, value in (("Designation", ctx["designation"]), ("Annual CTC", ctx["annual_ctc"]),
                         ("Date of joining", ctx["joining_date"]), ("Location", ctx["location"]),
                         ("Offer valid until", ctx["offer_expiry"])):
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(50, 8, _latin1(label), border=1, fill=True)
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 8, _latin1(value), border=1, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)
    # Letter body (the edited template)
    pdf.set_font("Helvetica", "", 10.5)
    for para in render_text(offer, hr_name).split("\n"):
        if para.strip():
            pdf.multi_cell(0, 5.6, _latin1(para), new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.ln(3)
    pdf.ln(10)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, "Accepted by: ______________________________    Date: ______________", new_x="LMARGIN", new_y="NEXT")
    out = io.BytesIO()
    pdf.output(out)
    return out.getvalue()


def save_pdf(db: Session, offer: Offer, *, hr_name: str, actor_id: int) -> CandidateDocument:
    """Generate the PDF and store it in the candidate's documents."""
    data = build_pdf(offer, hr_name)
    cand = offer.application.candidate
    safe_name = "_".join(cand.full_name.split())[:60]
    f = documents.store_bytes(data, f"Offer_Letter_{safe_name}_{offer.id}.pdf", allowed={"pdf"})
    doc = CandidateDocument(candidate_id=cand.id, category="offer_letter", original_filename=f.original_filename,
                            stored_filename=f.stored_filename, content_type=f.content_type, size_bytes=f.size_bytes,
                            sha256=f.sha256, uploaded_by_id=actor_id)
    db.add(doc)
    db.flush()
    offer.document_id = doc.id
    return doc
