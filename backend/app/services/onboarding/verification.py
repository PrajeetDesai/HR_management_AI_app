"""
Document verification (2.1): extract text, then compare it with what HR entered.

Extraction
    PDF with a text layer  -> pypdf
    Word .docx / .txt      -> python-docx / plain text
    Images, scanned PDFs   -> Tesseract OCR via pytesseract, *only* if Tesseract is installed
                              (TESSERACT_CMD in .env, or on PATH). Otherwise the document is
                              marked "OCR not available - verify manually" - never an error.

Checks (each: pass | warn | fail | manual)
    name            rapidfuzz similarity between the entered name and the document text
    date of birth   any date (or "Year of Birth") on the document vs the entered DOB
    Aadhaar number  12 digits, Verhoeff checksum, equal to the entered number
    PAN             AAAAA9999A format, 4th letter "P" (individual), equal to the entered PAN

Checks only *suggest*. HR always marks each document Verified or Rejected.
ID numbers never leave this module unmasked: check details show masked values only.
"""
from __future__ import annotations

import functools
import io
import logging
import re
import shutil
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from rapidfuzz import fuzz

from app.core.config import settings
from app.core.encryption import mask_aadhaar, mask_pan

logger = logging.getLogger(__name__)

NAME_PASS, NAME_WARN = 88, 75  # rapidfuzz scores (0-100)
IMAGE_EXTENSIONS = {"png", "jpg", "jpeg"}
DOCUMENT_EXTENSIONS = {"pdf", "docx", "txt"} | IMAGE_EXTENSIONS

# Which checks run for which document type
CHECKS_BY_TYPE = {
    "aadhaar": ("name", "dob", "aadhaar"),
    "pan": ("name", "dob", "pan"),
    "education_certificate": ("name",),
    "experience_letter": ("name",),
    "address_proof": ("name",),
    "photo": (),
    "other": (),
}


# ---------------------------------------------------------------------------
# Verhoeff checksum (Aadhaar's last digit)
# ---------------------------------------------------------------------------
_D = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
      [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
      [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
      [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
_P = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
      [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
      [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]
_INV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def verhoeff_valid(number: str) -> bool:
    if not number or not number.isdigit():
        return False
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def verhoeff_check_digit(number: str) -> str:
    """The digit to append so that number + digit passes the checksum (used for test/demo data)."""
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[(i + 1) % 8][int(ch)]]
    return str(_INV[c])


def normalize_aadhaar(value: str | None) -> str | None:
    if not value:
        return None
    return re.sub(r"[\s-]", "", value)


def aadhaar_problem(value: str | None) -> str | None:
    """None if the Aadhaar number is well formed, otherwise a human-readable reason."""
    digits = normalize_aadhaar(value)
    if not digits:
        return None
    if not re.fullmatch(r"[2-9]\d{11}", digits):
        return "Aadhaar must be 12 digits and not start with 0 or 1"
    if not verhoeff_valid(digits):
        return "This Aadhaar number fails the checksum - check for a typing mistake"
    return None


PAN_RE = re.compile(r"[A-Z]{5}[0-9]{4}[A-Z]")
PAN_ENTITY = {"P": "individual", "C": "company", "H": "HUF", "F": "firm", "A": "association", "T": "trust",
              "B": "body of individuals", "L": "local authority", "J": "artificial juridical person", "G": "government"}


def pan_problem(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().upper()
    if not PAN_RE.fullmatch(v):
        return "PAN must look like ABCDE1234F"
    if v[3] != "P":
        return f"The 4th letter '{v[3]}' means a {PAN_ENTITY.get(v[3], 'non-individual')} PAN; an employee's PAN has 'P'"
    return None


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------
@dataclass
class Extraction:
    text: str
    method: str  # pdf_text | ocr | docx | text | none
    note: str | None = None


def _tesseract_cmd() -> str | None:
    cmd = settings.tesseract_cmd.strip() or shutil.which("tesseract")
    return cmd if cmd and Path(cmd).exists() else None


@functools.lru_cache(maxsize=1)
def _ocr_ready(cmd: str | None) -> bool:
    if not cmd:
        return False
    try:
        import pytesseract

        pytesseract.pytesseract.tesseract_cmd = cmd
        pytesseract.get_tesseract_version()
        return True
    except Exception as exc:  # noqa: BLE001 - a broken install just means "no OCR"
        logger.warning("Tesseract found but not usable", extra={"error": str(exc)})
        return False


MAX_PDF_PAGES = 20  # identity documents and bills are short; this bounds the work for one upload


def ocr_available() -> bool:
    return _ocr_ready(_tesseract_cmd())


def ocr_status() -> dict:
    return {"available": ocr_available(), "languages": settings.ocr_languages}


def _ocr_image(image) -> str:
    import pytesseract

    return pytesseract.image_to_string(image.convert("L"), lang=settings.ocr_languages, timeout=60)


def extract_text(filename: str, data: bytes) -> Extraction:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    try:
        if ext == "txt":
            return Extraction(data.decode("utf-8", errors="replace"), "text")
        if ext == "docx":
            import docx

            doc = docx.Document(io.BytesIO(data))
            text = "\n".join(p.text for p in doc.paragraphs)
            text += "\n" + "\n".join(c.text for t in doc.tables for row in t.rows for c in row.cells)
            return Extraction(text, "docx")
        if ext == "pdf":
            from pypdf import PdfReader

            pages = PdfReader(io.BytesIO(data)).pages[:MAX_PDF_PAGES]
            text = "\n".join((page.extract_text() or "") for page in pages)
            if len(text.strip()) >= 20:
                return Extraction(text, "pdf_text")
            if not ocr_available():
                return Extraction(text, "none", "Scanned PDF with no text layer. OCR not available - verify manually.")
            images = [img for page in pages for img in page.images][:MAX_PDF_PAGES]
            parts = [_ocr_image(img.image) for img in images]
            return Extraction("\n".join(parts), "ocr", None if parts else "No readable images in this PDF - verify manually.")
        if ext in IMAGE_EXTENSIONS:
            if not ocr_available():
                return Extraction("", "none", "OCR not available - verify manually.")
            from PIL import Image

            return Extraction(_ocr_image(Image.open(io.BytesIO(data))), "ocr")
    except Exception as exc:  # noqa: BLE001 - unreadable files are flagged, never a crash
        logger.warning("Text extraction failed", extra={"file": filename, "error": str(exc)})
        return Extraction("", "none", "Could not read this file - verify manually.")
    return Extraction("", "none", "This file type is not read automatically - verify manually.")


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------
@dataclass
class Expected:
    full_name: str
    date_of_birth: date | None = None
    aadhaar_number: str | None = None
    pan_number: str | None = None


@dataclass
class Check:
    key: str
    label: str
    status: str  # pass | warn | fail | manual
    detail: str

    def as_dict(self) -> dict:
        return {"key": self.key, "label": self.label, "status": self.status, "detail": self.detail}


def _norm_words(s: str) -> str:
    return " ".join(re.sub(r"[^a-z]+", " ", s.lower()).split())


def name_score(name: str, text: str) -> int:
    """Best fuzzy match of the name against any line of the text (0-100)."""
    target = _norm_words(name)
    if not target or not text.strip():
        return 0
    lines = [_norm_words(line) for line in text.splitlines()]
    best = max((fuzz.token_set_ratio(target, line) for line in lines if line), default=0)
    best = max(best, fuzz.partial_ratio(target, _norm_words(text)))
    return int(round(best))


def check_name(name: str, text: str) -> Check:
    score = name_score(name, text)
    if score >= NAME_PASS:
        return Check("name", "Name", "pass", f"Matches the entered name ({score}% similar)")
    if score >= NAME_WARN:
        return Check("name", "Name", "warn", f"Partly matches the entered name ({score}% similar) - check spelling")
    return Check("name", "Name", "fail", f"Entered name not found on the document ({score}% similar)")


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DATE_PATTERNS = [
    (re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})\b"), lambda m: (int(m[3]), int(m[2]), int(m[1]))),  # dd/mm/yyyy
    (re.compile(r"\b(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})\b"), lambda m: (int(m[1]), int(m[2]), int(m[3]))),  # yyyy-mm-dd
    (re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3})[a-z]*\.?,?\s+(\d{4})\b"),
     lambda m: (int(m[3]), MONTHS.get(m[2].lower()[:3], 0), int(m[1]))),  # 12 Mar 1990
]
_YOB = re.compile(r"(?:year\s+of\s+birth|yob)\W{0,3}(\d{4})", re.I)


def find_dates(text: str) -> list[date]:
    found = []
    for pattern, parts in _DATE_PATTERNS:
        for m in pattern.finditer(text):
            try:
                found.append(date(*parts(m)))
            except ValueError:
                continue
    return found


def check_dob(dob: date | None, text: str) -> Check:
    if dob is None:
        return Check("dob", "Date of birth", "manual", "Enter the joiner's date of birth to compare it")
    dates = find_dates(text)
    if dob in dates:
        return Check("dob", "Date of birth", "pass", f"{dob.strftime('%d %b %Y')} found on the document")
    years = [int(y) for y in _YOB.findall(text)]
    if dob.year in years:
        return Check("dob", "Date of birth", "pass", f"Year of birth {dob.year} matches")
    plausible = [d for d in dates if 1940 <= d.year <= datetime.now().year - 14]
    if plausible or years:
        shown = plausible[0].strftime("%d %b %Y") if plausible else str(years[0])
        return Check("dob", "Date of birth", "fail", f"Document shows {shown}; entered {dob.strftime('%d %b %Y')}")
    return Check("dob", "Date of birth", "manual", "No date of birth found on the document - check it by eye")


_AADHAAR_RE = re.compile(r"(?<!\d)([2-9]\d{3})[\s-]?(\d{4})[\s-]?(\d{4})(?!\d)")
_MASKED_AADHAAR_RE = re.compile(r"[xX*]{4}[\s-]?[xX*]{4}[\s-]?(\d{4})(?!\d)")


def check_aadhaar(entered: str | None, text: str) -> Check:
    found = ["".join(m.groups()) for m in _AADHAAR_RE.finditer(text)]
    valid = [n for n in found if verhoeff_valid(n)]
    entered = normalize_aadhaar(entered)
    if not found:
        last4 = _MASKED_AADHAAR_RE.findall(text)
        if last4 and entered:
            ok = entered[-4:] in last4
            return Check("aadhaar", "Aadhaar number", "pass" if ok else "fail",
                         "Last 4 digits match (masked Aadhaar)" if ok else f"Masked Aadhaar ends {last4[0]}; entered {mask_aadhaar(entered)}")
        return Check("aadhaar", "Aadhaar number", "manual", "No Aadhaar number found on the document - check it by eye")
    if not valid:
        return Check("aadhaar", "Aadhaar number", "fail", f"{mask_aadhaar(found[0])} on the document fails the Verhoeff checksum")
    if not entered:
        return Check("aadhaar", "Aadhaar number", "warn", f"Document shows {mask_aadhaar(valid[0])}; enter the Aadhaar number to compare")
    if entered in valid:
        return Check("aadhaar", "Aadhaar number", "pass", f"{mask_aadhaar(entered)} matches and passes the checksum")
    return Check("aadhaar", "Aadhaar number", "fail", f"Document shows {mask_aadhaar(valid[0])}; entered {mask_aadhaar(entered)}")


def check_pan(entered: str | None, text: str) -> Check:
    found = list(dict.fromkeys(PAN_RE.findall(text.upper())))
    entered = entered.strip().upper() if entered else None
    if not found:
        return Check("pan", "PAN", "manual", "No PAN found on the document - check it by eye")
    if not entered:
        return Check("pan", "PAN", "warn", f"Document shows {mask_pan(found[0])}; enter the PAN to compare")
    if entered not in found:
        return Check("pan", "PAN", "fail", f"Document shows {mask_pan(found[0])}; entered {mask_pan(entered)}")
    problem = pan_problem(entered)
    if problem:
        return Check("pan", "PAN", "warn", f"{mask_pan(entered)} matches, but: {problem}")
    return Check("pan", "PAN", "pass", f"{mask_pan(entered)} matches; valid individual PAN format")


def run_checks(doc_type: str, extraction: Extraction, expected: Expected) -> list[dict]:
    keys = CHECKS_BY_TYPE.get(doc_type, ())
    if not keys:
        return [Check("manual", "Review", "manual", "No automatic checks for this document type").as_dict()]
    if not extraction.text.strip():
        return [Check("text", "Text extraction", "manual", extraction.note or "No text could be read - verify manually").as_dict()]
    text = extraction.text
    out: list[Check] = []
    for key in keys:
        if key == "name":
            out.append(check_name(expected.full_name, text))
        elif key == "dob":
            out.append(check_dob(expected.date_of_birth, text))
        elif key == "aadhaar":
            out.append(check_aadhaar(expected.aadhaar_number, text))
        elif key == "pan":
            out.append(check_pan(expected.pan_number, text))
    return [c.as_dict() for c in out]


def summarize(checks: list[dict]) -> str:
    """Overall suggestion for a document: match | mismatch | review."""
    statuses = {c["status"] for c in checks}
    if "fail" in statuses:
        return "mismatch"
    if statuses == {"pass"}:
        return "match"
    return "review"


def mask_ids(text: str) -> str:
    """Hide Aadhaar and PAN numbers in text shown on screen."""
    text = _AADHAAR_RE.sub(lambda m: mask_aadhaar("".join(m.groups())), text)
    return PAN_RE.sub(lambda m: mask_pan(m.group(0)), text)


__all__ = ["Expected", "Extraction", "aadhaar_problem", "check_aadhaar", "check_dob", "check_name", "check_pan",
           "extract_text", "find_dates", "mask_ids", "name_score", "ocr_available", "ocr_status", "pan_problem",
           "run_checks", "summarize", "verhoeff_check_digit", "verhoeff_valid"]
