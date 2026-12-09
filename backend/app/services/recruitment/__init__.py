"""
Recruitment services.

    parsing     resume text extraction (PDF/DOCX), rule-based field extraction, portal CSV/Excel import
    scoring     TF-IDF similarity + rule checks -> match % with reasons
    pipeline    stage moves and their rules (history, "joined" needs an accepted offer)
    scheduling  interview clash detection and free-slot suggestions
    ics         RFC 5545 calendar invites
    calendars   optional Google Calendar / Microsoft Graph free-busy checks
    texts       JD and email drafts (LLM with template fallback)
    offers      offer letter rendering + PDF (fpdf2)
    hooks       approval-engine decision hooks for requisitions and offers

Importing this package registers the approval hooks.
"""
from app.services.recruitment import hooks  # noqa: F401  (registers @on_decision hooks)
