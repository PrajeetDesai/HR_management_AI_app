"""
AI-assisted text: job descriptions and candidate emails.

Every function returns (text, source) where source is "ai" or "template".
If LLM_PROVIDER is disabled or the AI call fails, a well-written template is
used instead - the feature never breaks. HR always reviews and edits before
anything is saved or sent.

Privacy (DPDP): prompts never contain the candidate's name, email or phone.
Emails are drafted with placeholders like {candidate_first_name} that are
filled in locally after the AI responds.
"""
from __future__ import annotations

import logging
import re

from app.core.config import settings
from app.services import llm

logger = logging.getLogger(__name__)

EMPLOYMENT_TYPES = {"full_time": "Full-time", "part_time": "Part-time", "contract": "Contract", "internship": "Internship"}


def fill(template: str, values: dict) -> str:
    """Replace {key} placeholders we know about; leave anything else untouched."""
    def repl(m: re.Match) -> str:
        key = m.group(1)
        return str(values[key]) if key in values and values[key] is not None else m.group(0)
    return re.sub(r"\{([a-z_]+)\}", repl, template)


def _try_llm(prompt: str, system: str, max_tokens: int = 1500) -> str | None:
    try:
        text = llm.generate_text(prompt, system=system, max_tokens=max_tokens)
        return text.strip() or None
    except llm.LLMError as exc:  # includes LLMDisabledError
        logger.info("LLM unavailable, using template", extra={"reason": str(exc)})
        return None


# ---------------------------------------------------------------------------
# Job descriptions (1.1)
# ---------------------------------------------------------------------------
JD_SYSTEM = ("You are an experienced HR business partner at an Indian company. Write clear, inclusive, "
             "bias-free job descriptions in plain English. Use short sections with headings and bullet points. "
             "Do not invent salary figures, benefits or company facts that were not given.")


def _exp_text(exp_min, exp_max) -> str:
    if exp_min and exp_max:
        return f"{exp_min:g}-{exp_max:g} years"
    if exp_min:
        return f"{exp_min:g}+ years"
    return "Freshers welcome"


def jd_template(f: dict) -> str:
    skills = [s for s in f.get("skills", []) if s]
    nice = [s for s in f.get("skills_preferred", []) if s]
    loc = f.get("location") or "our office"
    etype = EMPLOYMENT_TYPES.get(f.get("employment_type") or "full_time", "Full-time")
    dept = f" in our {f['department']} team" if f.get("department") else ""
    lines = [
        f"{f['title']}",
        f"{etype} · {loc}{' (remote friendly)' if f.get('remote_ok') else ''} · Experience: {_exp_text(f.get('experience_min'), f.get('experience_max'))}",
        "",
        "About the role",
        f"We are looking for a {f['title']}{dept} at {settings.company_name}. You will take ownership of your work, "
        "collaborate closely with colleagues across teams and help us deliver high-quality results for our customers.",
        "",
        "What you will do",
        f"- Deliver the core responsibilities of a {f['title']} with quality and on time",
        "- Work with stakeholders to understand requirements and priorities",
        "- Share knowledge, review work of peers and improve how the team works",
        "- Keep documentation and reporting up to date",
        "",
        "What you bring",
        f"- {_exp_text(f.get('experience_min'), f.get('experience_max'))} of relevant experience",
        *[f"- Hands-on experience with {s}" for s in skills],
        "- Clear written and spoken communication",
    ]
    if nice:
        lines += ["", "Nice to have", *[f"- {s}" for s in nice]]
    if f.get("notes"):
        lines += ["", "Additional information", f["notes"]]
    lines += ["", "Why join us",
              f"- Work with a supportive team at {settings.company_name}",
              "- Learning budget and clear growth paths",
              "- Equal opportunity employer - we welcome applicants of every background"]
    return "\n".join(lines)


def generate_jd(fields: dict) -> tuple[str, str]:
    prompt = (
        "Write a job description using only these details:\n"
        f"Job title: {fields['title']}\n"
        f"Department: {fields.get('department') or 'not specified'}\n"
        f"Employment type: {EMPLOYMENT_TYPES.get(fields.get('employment_type') or 'full_time')}\n"
        f"Location: {fields.get('location') or 'not specified'}{' (remote allowed)' if fields.get('remote_ok') else ''}\n"
        f"Experience: {_exp_text(fields.get('experience_min'), fields.get('experience_max'))}\n"
        f"Must-have skills: {', '.join(fields.get('skills') or []) or 'not specified'}\n"
        f"Nice-to-have skills: {', '.join(fields.get('skills_preferred') or []) or 'none'}\n"
        f"Company name: {settings.company_name}\n"
        f"Extra notes from HR: {fields.get('notes') or 'none'}\n\n"
        "Sections: About the role, What you will do (5-7 bullets), What you bring, Nice to have, Why join us. "
        "Plain text only (no markdown symbols other than '-' bullets). Under 450 words."
    )
    text = _try_llm(prompt, JD_SYSTEM)
    return (text, "ai") if text else (jd_template(fields), "template")


# ---------------------------------------------------------------------------
# Candidate emails (1.11)
# ---------------------------------------------------------------------------
EMAIL_KINDS = {
    "status_update": "a friendly update telling the candidate their application has moved to the {stage_label} stage and what happens next",
    "reminder": "a polite reminder about the upcoming {round_name} interview on {interview_time}" ,
    "general_reminder": "a polite reminder asking the candidate to reply to our previous email and share any pending documents",
    "rejection": "a respectful, kind rejection that thanks the candidate, does not give a specific reason, and encourages future applications",
    "interview_invite": "an invitation to the {round_name} interview on {interview_time} ({interview_mode}{interview_location_suffix})",
}

TEMPLATES = {
    "status_update": ("Update on your application for {job_title}",
                      "Dear {candidate_first_name},\n\nThank you for your interest in the {job_title} role at {company}. "
                      "We are pleased to let you know that your application has moved to the {stage_label} stage.\n\n"
                      "Our team will be in touch shortly with the next steps. If you have any questions in the meantime, just reply to this email.\n\n"
                      "Best regards,\n{sender_name}\n{company}"),
    "reminder": ("Reminder: {round_name} interview on {interview_time}",
                 "Dear {candidate_first_name},\n\nThis is a friendly reminder of your {round_name} interview for the {job_title} role "
                 "on {interview_time} ({interview_mode}{interview_location_suffix}).\n\n"
                 "Please let us know as soon as possible if you need to reschedule.\n\nBest regards,\n{sender_name}\n{company}"),
    "general_reminder": ("Following up on your application for {job_title}",
                         "Dear {candidate_first_name},\n\nWe are following up on our previous email about the {job_title} role at {company}. "
                         "Could you please reply at your earliest convenience and share any pending documents?\n\n"
                         "Best regards,\n{sender_name}\n{company}"),
    "rejection": ("Your application for {job_title}",
                  "Dear {candidate_first_name},\n\nThank you for the time you invested in applying for the {job_title} role at {company} "
                  "and for your interest in joining us.\n\nAfter careful consideration, we have decided not to move forward with your "
                  "application at this time. This was not an easy decision, and we would be glad to hear from you again for future openings.\n\n"
                  "We wish you every success.\n\nKind regards,\n{sender_name}\n{company}"),
    "interview_invite": ("Interview invitation: {job_title} - {round_name}",
                         "Dear {candidate_first_name},\n\nThank you for your interest in the {job_title} role at {company}. "
                         "We would like to invite you to a {round_name} interview.\n\n"
                         "When: {interview_time}\nMode: {interview_mode}{interview_location_suffix}\n\n"
                         "A calendar invite is attached. Please reply to confirm, or let us know if you need a different time.\n\n"
                         "Best regards,\n{sender_name}\n{company}"),
}

EMAIL_SYSTEM = ("You write short, warm, professional recruitment emails for an Indian company. "
                "Keep placeholders in curly braces exactly as given (for example {candidate_first_name}); never invent names, "
                "dates, salaries or other facts. Return the subject on the first line as 'Subject: ...', then a blank line, then the body.")


GREETING = re.compile(r"\A\s*(dear|hi|hello)\b[^\n]*\n+", re.I)
# A short closing line ("Kind regards,"), not a sentence that happens to start with the same words
SIGN_OFF = re.compile(r"^[ \t]*(best regards|kind regards|warm regards|with regards|regards|sincerely|best wishes|thanks and regards|"
                      r"thanks|thank you|cheers)\b[^\n]{0,12}$", re.I | re.M)


def _own_greeting_and_sign_off(body: str) -> str:
    """The greeting and sign-off are ours, with the real names: a small model sometimes makes up names there."""
    body = GREETING.sub("", body.strip(), count=1)
    found = list(SIGN_OFF.finditer(body))
    m = found[-1] if found else None  # the last one: everything after it is the model's signature
    closing = m.group(1)[0].upper() + m.group(1)[1:].lower() if m else "Best regards"
    if m:
        body = body[:m.start()]
    return f"Dear {{candidate_first_name}},\n\n{body.strip()}\n\n{closing},\n{{sender_name}}\n{{company}}"


def draft_email(kind: str, values: dict, *, use_ai: bool = True) -> tuple[str, str, str]:
    """Return (subject, body, source) with placeholders filled from `values`. use_ai=False: the template, at once."""
    if kind not in TEMPLATES:
        kind = "status_update"
    # Only non-personal facts go into the prompt.
    purpose = fill(EMAIL_KINDS[kind], {k: v for k, v in values.items() if k not in ("candidate_first_name", "candidate_name")})
    prompt = (f"Write {purpose}.\nRole: {values.get('job_title')}\nCompany: {{company}}\n"
              "Greet with 'Dear {candidate_first_name},' and sign off with '{sender_name}' and '{company}'. "
              "Use no other placeholders, and do not mention dates, times or places that are not given above. Under 140 words.")
    out = _try_llm(prompt, EMAIL_SYSTEM, max_tokens=600) if use_ai else None
    if out:
        m = re.match(r"\s*subject\s*:\s*(.+?)\s*\n+(.*)", out, re.I | re.S)
        if m:
            subject = re.sub(r"^\s*(re|fwd?)\s*:\s*", "", m.group(1).strip(), flags=re.I)
            subject, body = fill(subject, values), fill(_own_greeting_and_sign_off(m.group(2)), values)
            if not re.search(r"\{[a-z_]+\}", subject + body):
                return subject, body, "ai"
            # A small local model sometimes adds gaps of its own ({date}, {location}): nobody could fill them in
            logger.info("AI draft has placeholders we cannot fill, using the template")
    subject, body = TEMPLATES[kind]
    return fill(subject, values), fill(body, values), "template"
