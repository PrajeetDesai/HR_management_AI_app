"""
Onboarding services.

    verification  text extraction (pypdf / python-docx / optional Tesseract OCR), rapidfuzz name match,
                  date-of-birth match, Aadhaar (Verhoeff) and PAN checks
    codes         employee code generation (prefix + year + sequence, format in Settings)
    workflow      joiners, checklists, documents, step rules, employee record + login, completion
    texts         welcome email draft (LLM with template fallback)

Importing this package registers the recruitment `on_joined` hook, so a candidate
moved to Joined automatically gets an onboarding record.
"""
from app.services.onboarding import workflow  # noqa: F401  (registers the on_joined hook)
