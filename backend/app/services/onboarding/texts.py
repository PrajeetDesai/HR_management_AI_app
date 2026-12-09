"""
Welcome email for a new joiner: AI draft with a template fallback (same pattern as recruitment).

Privacy (DPDP): the prompt never contains the joiner's name, email, phone or ID
numbers - only the role, joining date and induction plan. Placeholders such as
{first_name} are filled in locally after the AI responds. HR edits before sending.
"""
from __future__ import annotations

from app.core.config import settings
from app.services.recruitment.texts import _try_llm, fill

SYSTEM = ("You write warm, concise, professional welcome emails for new employees of an Indian company. "
          "Plain text, no markdown. Keep the placeholders exactly as given in {braces}. Do not invent facts.")

TEMPLATE_SUBJECT = "Welcome to {company}, {first_name}!"
TEMPLATE_BODY = """Dear {first_name},

Welcome to {company}! We are delighted that you are joining us as {designation} on {joining_date}.

Here is what to expect in your first days:
- Your manager: {manager_name}
{induction_lines}
- Please bring your original ID proofs and certificates for verification.

If you have any questions before you join, just reply to this email.

Warm regards,
{sender_name}
{company}"""


def draft_welcome(values: dict) -> tuple[str, str, str]:
    """Returns (subject, body, source) with placeholders filled in."""
    plan = values.get("induction_lines") or "- Your induction schedule will be shared shortly."
    prompt = (
        "Write a welcome email for a new employee.\n"
        f"Role: {values.get('designation')}\nJoining date: {values.get('joining_date')}\n"
        f"Induction plan:\n{plan}\n\n"
        "Use these placeholders literally: {first_name} for the greeting, {manager_name} for the manager, "
        "{sender_name} and {company} for the sign-off. Return the subject on the first line starting with 'Subject:', "
        "then a blank line, then the body."
    )
    text = _try_llm(prompt, SYSTEM, max_tokens=700)
    if text and text.lower().startswith("subject:"):
        subject, _, body = text.partition("\n")
        subject, body, source = subject.split(":", 1)[1].strip(), body.strip(), "ai"
    else:
        subject, body, source = TEMPLATE_SUBJECT, TEMPLATE_BODY, "template"
    values = {"company": settings.company_name, **values, "induction_lines": plan}
    return fill(subject, values), fill(body, values), source
