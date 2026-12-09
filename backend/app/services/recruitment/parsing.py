"""
Resume and job-portal file parsing (rule based - no AI needed).

extract_text(filename, data)      PDF (pypdf), DOCX (python-docx) or TXT -> plain text
parse_resume(text, skills)        name, email, phone, location, experience, education, skills
parse_portal_file(filename, data) CSV / XLSX exports from job portals -> list of candidate dicts
find_skills(text, skills)         skills from the editable dictionary found in a text

Skills come from the editable SkillDictionary (name + aliases), so HR controls
what is recognised. Everything here is deterministic and unit-tested.
"""
from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from itertools import islice

from app.core.errors import AppError

RESUME_EXTENSIONS = {"pdf", "docx", "txt"}
IMPORT_EXTENSIONS = {"csv", "xlsx"}
MAX_IMPORT_ROWS = 5000
MAX_TEXT_CHARS = 60_000  # enough for any resume; protects scoring from huge files


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------
def extract_text(filename: str, data: bytes) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    try:
        if ext == "pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise AppError("This PDF is password-protected.", code="pdf_encrypted")
            text = "\n".join((page.extract_text() or "") for page in reader.pages[:20])
        elif ext == "docx":
            import docx

            document = docx.Document(io.BytesIO(data))
            parts = [p.text for p in document.paragraphs]
            for table in document.tables:
                for row in table.rows:
                    parts.append(" | ".join(cell.text for cell in row.cells))
            text = "\n".join(parts)
        elif ext == "txt":
            text = data.decode("utf-8", errors="replace")
        else:
            raise AppError(f"Resumes must be PDF, DOCX or TXT (got .{ext or '?'})", code="invalid_file_type")
    except AppError:
        raise
    except Exception as exc:  # corrupt or unusual file
        raise AppError("Could not read this file - it may be damaged or scanned without text.", code="unreadable_file") from exc
    text = re.sub(r"[ \t ]+", " ", text).replace("\r", "")
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:MAX_TEXT_CHARS]


# ---------------------------------------------------------------------------
# Normalisation helpers (also used for de-duplication)
# ---------------------------------------------------------------------------
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?91[\s-]?|0)?[6-9]\d{2}[\s-]?\d{3}[\s-]?\d{4}\b|\+?\d[\d\s()-]{8,16}\d")


def normalize_email(value: str | None) -> str | None:
    if not value:
        return None
    m = EMAIL_RE.search(str(value))
    return m.group(0).lower() if m else None


def normalize_phone(value: str | None) -> str | None:
    """Digits only; Indian numbers reduced to their 10-digit form."""
    if value is None:
        return None
    digits = re.sub(r"\D", "", str(value))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits if 8 <= len(digits) <= 15 else None


CITY_ALIASES = {
    "bangalore": "Bengaluru", "bengaluru": "Bengaluru", "mumbai": "Mumbai", "bombay": "Mumbai", "navi mumbai": "Navi Mumbai",
    "thane": "Thane", "pune": "Pune", "hyderabad": "Hyderabad", "chennai": "Chennai", "madras": "Chennai",
    "new delhi": "Delhi", "delhi": "Delhi", "noida": "Noida", "gurgaon": "Gurugram", "gurugram": "Gurugram",
    "kolkata": "Kolkata", "calcutta": "Kolkata", "ahmedabad": "Ahmedabad", "vadodara": "Vadodara", "baroda": "Vadodara",
    "surat": "Surat", "jaipur": "Jaipur", "kochi": "Kochi", "cochin": "Kochi", "indore": "Indore", "chandigarh": "Chandigarh",
    "coimbatore": "Coimbatore", "nagpur": "Nagpur", "lucknow": "Lucknow", "bhubaneswar": "Bhubaneswar", "remote": "Remote",
}
_CITY_RE = re.compile(r"\b(" + "|".join(sorted(map(re.escape, CITY_ALIASES), key=len, reverse=True)) + r")\b", re.I)


def normalize_city(value: str | None) -> str | None:
    if not value:
        return None
    m = _CITY_RE.search(value)
    return CITY_ALIASES[m.group(1).lower()] if m else value.strip().title()[:120]


# ---------------------------------------------------------------------------
# Skills
# ---------------------------------------------------------------------------
_AMBIGUOUS = {"go", "r", "c", "ai", "ml", "qa", "ba", "pr", "hr"}


@lru_cache(maxsize=4096)
def _skill_pattern(term: str) -> re.Pattern:
    body = re.escape(term.strip())
    flags = 0 if term.strip().lower() in _AMBIGUOUS or len(term.strip()) <= 2 else re.I
    return re.compile(rf"(?<![A-Za-z0-9+#]){body}(?![A-Za-z0-9+#])", flags)


def find_skills(text: str, skills: Iterable[tuple[str, list[str]]]) -> list[str]:
    """Return canonical skill names (from the dictionary) mentioned in text."""
    found, lowered = [], text.lower()
    for name, aliases in skills:
        for term in [name, *(aliases or [])]:
            # The plain search is much faster than the pattern, and most skills aren't in most texts.
            if term and term.strip().lower() in lowered and _skill_pattern(term).search(text):
                found.append(name)
                break
    return found


def canonical_skills(values: Iterable[str], skills: Iterable[tuple[str, list[str]]]) -> list[str]:
    """Map free-text skills (e.g. from a portal export) onto dictionary names; keep unknown ones as typed."""
    lookup = {}
    for name, aliases in skills:
        for term in [name, *(aliases or [])]:
            lookup[term.strip().lower()] = name
    out: list[str] = []
    for v in values:
        v = v.strip()
        if not v:
            continue
        name = lookup.get(v.lower(), v[:80])
        if name.lower() not in {o.lower() for o in out}:
            out.append(name)
    return out


# ---------------------------------------------------------------------------
# Experience, education, salary, notice period
# ---------------------------------------------------------------------------
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_EXPLICIT_EXP = [
    re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*\+?\s*(?:years?|yrs?)(?:\s+and\s+\d{1,2}\s+months?)?(?:\s+of)?\s+"
               r"(?:total\s+|overall\s+|professional\s+|relevant\s+|work\s+|industry\s+|it\s+)?(?:work\s+)?experience", re.I),
    re.compile(r"experience\s*(?:of|:|-|–)?\s*(\d{1,2}(?:\.\d{1,2})?)\s*\+?\s*(?:years?|yrs?)", re.I),
]
_RANGE = re.compile(
    r"(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*)?((?:19|20)\d{2})\s*(?:-|–|—|to)\s*"
    r"(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*)?((?:19|20)\d{2}|present|current|now|till\s+date|today)", re.I)
_EDU_WORDS = re.compile(r"b\.?\s?tech|b\.?e\b|bachelor|master|m\.?\s?tech|mba|mca|bca|b\.?sc|m\.?sc|b\.?com|m\.?com|"
                        r"university|college|school|school|ssc|hsc|12th|10th|diploma|degree|cgpa|gpa", re.I)


def experience_from_text(text: str, today: date | None = None) -> float | None:
    """Years of experience: an explicit statement wins; otherwise the merged
    length of employment date ranges (education lines are ignored)."""
    for pattern in _EXPLICIT_EXP:
        values = [float(m.group(1)) for m in pattern.finditer(text) if float(m.group(1)) <= 45]
        if values:
            return round(max(values), 1)
    today = today or date.today()
    spans = []
    for line in text.splitlines():
        if _EDU_WORDS.search(line):
            continue
        for m in _RANGE.finditer(line):
            m1, y1, m2, y2 = m.groups()
            start = (int(y1), _MONTHS.get((m1 or "jan")[:3].lower(), 1))
            if y2.lower()[:4].isdigit():
                end = (int(y2), _MONTHS.get((m2 or "dec")[:3].lower(), 12))
            else:
                end = (today.year, today.month)
            s, e = start[0] * 12 + start[1], end[0] * 12 + end[1]
            if 0 < e - s < 45 * 12:
                spans.append((s, e))
    if not spans:
        return None
    spans.sort()
    merged = [list(spans[0])]
    for s, e in spans[1:]:
        if s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    months = sum(e - s + 1 for s, e in merged)  # inclusive of the end month
    return round(months / 12, 1)


_EDUCATION = [
    (r"\bph\.?\s?d\b|doctorate", "PhD"),
    (r"\bm\.?\s?tech\b|\bm\.e\.?(?=\s|,|$)|master of (?:technology|engineering)", "M.Tech / M.E."),
    (r"\bmba\b|\bpgdm\b|master of business", "MBA / PGDM"),
    (r"\bmca\b|master of computer applications", "MCA"),
    (r"\bm\.?\s?sc\b|master of science", "M.Sc"),
    (r"\bm\.?\s?com\b|master of commerce", "M.Com"),
    (r"\bchartered accountant\b|\bca\b(?= final| inter|,|\s*\(icai)", "Chartered Accountant"),
    (r"\bb\.?\s?tech\b|\bb\.e\.?(?=\s|,|$)|bachelor of (?:technology|engineering)", "B.Tech / B.E."),
    (r"\bbca\b|bachelor of computer applications", "BCA"),
    (r"\bb\.?\s?sc\b|bachelor of science", "B.Sc"),
    (r"\bb\.?\s?com\b|bachelor of commerce", "B.Com"),
    (r"\bbba\b|bachelor of business", "BBA"),
    (r"\bb\.?a\.?(?=\s|,|$)|bachelor of arts", "B.A."),
    (r"\bdiploma\b", "Diploma"),
]


def education_from_text(text: str) -> list[str]:
    return [label for pattern, label in _EDUCATION if re.search(pattern, text, re.I)]


def parse_salary(value) -> int | None:
    """'12 LPA', '12.5 lakhs', '12,00,000', '1.2 Cr', 1200000 -> annual INR."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        amount = float(value)
        return int(amount * 100_000) if amount <= 200 else int(amount)
    s = str(value).lower().replace(",", "").replace("₹", "").replace("inr", "").replace("rs.", "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    amount = float(m.group(1))
    if re.search(r"cr|crore", s):
        return int(amount * 10_000_000)
    if re.search(r"lpa|lakh|lac|\bl\b|l$", s) or amount <= 200:
        return int(amount * 100_000)
    if re.search(r"\bk\b|k$", s):
        return int(amount * 1000)
    return int(amount)


def parse_experience(value) -> float | None:
    """'5 years 6 months', '5y 6m', '5.5', '5+ yrs', '8 months' -> years."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 1)
    s = str(value).lower()
    years = re.search(r"(\d+(?:\.\d+)?)\s*\+?\s*(?:y|yr|yrs|year|years)\b", s)
    months = re.search(r"(\d+)\s*(?:m|mo|mos|month|months)\b", s)
    if years or months:
        return round((float(years.group(1)) if years else 0) + (int(months.group(1)) / 12 if months else 0), 1)
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    return round(float(m.group(1)), 1) if m else None


def parse_notice(value) -> int | None:
    if value is None or value == "":
        return None
    s = str(value).lower()
    if "immediate" in s:
        return 0
    m = re.search(r"(\d+)\s*(day|week|month)?", s)
    if not m:
        return None
    n = int(m.group(1))
    unit = m.group(2) or ("month" if n <= 6 else "day")
    return n * {"day": 1, "week": 7, "month": 30}[unit]


# ---------------------------------------------------------------------------
# Resume parsing
# ---------------------------------------------------------------------------
@dataclass
class ParsedCandidate:
    full_name: str | None = None
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    current_title: str | None = None
    current_company: str | None = None
    total_experience: float | None = None
    education: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    notice_period_days: int | None = None
    expected_salary: int | None = None
    current_salary: int | None = None
    resume_text: str = ""

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


_NAME_STOP = re.compile(r"resume|curriculum|vitae|\bcv\b|profile|@|\d|address|phone|email|mobile|summary|objective", re.I)


def _name_from_text(lines: list[str]) -> str | None:
    for line in lines[:6]:
        line = line.strip(" :|-•\t")
        if line.lower().startswith("name"):
            line = re.sub(r"^name\s*[:\-]\s*", "", line, flags=re.I)
        words = line.split()
        if 2 <= len(words) <= 4 and not _NAME_STOP.search(line) and all(re.fullmatch(r"[A-Za-z.'-]+", w) for w in words):
            return " ".join(w.capitalize() if w.isupper() or w.islower() else w for w in words)
    return None


def name_from_filename(filename: str) -> str | None:
    stem = re.sub(r"\.[a-z0-9]+$", "", filename, flags=re.I)
    stem = re.sub(r"(?i)resume|cv|curriculum|vitae|updated|final|\d+", " ", stem)
    words = [w for w in re.split(r"[\s_\-.()]+", stem) if w.isalpha()]
    return " ".join(w.capitalize() for w in words[:3]) if words else None


def parse_resume(text: str, skills: Iterable[tuple[str, list[str]]], *, filename: str = "") -> ParsedCandidate:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    p = ParsedCandidate(resume_text=text)
    p.email = normalize_email(text)
    phone_match = PHONE_RE.search(text)
    p.phone = normalize_phone(phone_match.group(0)) if phone_match else None
    p.full_name = _name_from_text(lines) or name_from_filename(filename) or (p.email.split("@")[0].replace(".", " ").title() if p.email else None)

    head = "\n".join(lines[:25])
    loc_line = next((ln for ln in lines[:30] if re.search(r"location|address|based in|city", ln, re.I)), "")
    p.location = normalize_city(loc_line) if loc_line and _CITY_RE.search(loc_line) else (normalize_city(head) if _CITY_RE.search(head) else None)

    m = re.search(r"(?:current\s+)?(?:designation|role|position)\s*[:\-]\s*(.+)", text, re.I)
    if m:
        p.current_title = m.group(1).strip()[:150]
    m = re.search(r"(?:current\s+)?(?:company|employer|organi[sz]ation)\s*[:\-]\s*(.+)", text, re.I)
    if m:
        p.current_company = m.group(1).strip()[:150]
    if not p.current_title:
        m = re.search(r"^([A-Z][A-Za-z /&-]{2,60}?)\s+(?:at|@)\s+([A-Z][\w &.,-]{1,60})$", head, re.M)
        if m:
            p.current_title, p.current_company = m.group(1).strip(), p.current_company or m.group(2).strip()

    p.total_experience = experience_from_text(text)
    p.education = education_from_text(text)
    p.skills = find_skills(text, skills)
    m = re.search(r"notice\s*period\s*[:\-]?\s*([^\n]{1,30})", text, re.I)
    p.notice_period_days = parse_notice(m.group(1)) if m else None
    m = re.search(r"expected\s*(?:ctc|salary)\s*[:\-]?\s*([^\n]{1,30})", text, re.I)
    p.expected_salary = parse_salary(m.group(1)) if m else None
    m = re.search(r"current\s*(?:ctc|salary)\s*[:\-]?\s*([^\n]{1,30})", text, re.I)
    p.current_salary = parse_salary(m.group(1)) if m else None
    return p


# ---------------------------------------------------------------------------
# Job-portal exports (CSV / Excel)
# ---------------------------------------------------------------------------
COLUMN_SYNONYMS = {
    "full_name": {"name", "fullname", "candidatename", "candidate", "applicantname"},
    "email": {"email", "emailid", "emailaddress", "mail", "emailidprimary"},
    "phone": {"phone", "mobile", "mobileno", "mobilenumber", "phonenumber", "contact", "contactnumber", "phoneno"},
    "location": {"location", "currentlocation", "city", "currentcity"},
    "total_experience": {"experience", "totalexperience", "totalexp", "exp", "workexperience", "experienceyears",
                         "experienceinyears", "totalexperienceinyears"},
    "skills": {"skills", "keyskills", "skillset", "itskills"},
    "current_title": {"designation", "currentdesignation", "title", "currenttitle", "role", "jobtitle"},
    "current_company": {"company", "currentcompany", "employer", "currentemployer", "organization", "organisation"},
    "expected_salary": {"expectedctc", "expectedsalary", "expected", "expectedctcinlacs", "expectedctclpa"},
    "current_salary": {"currentctc", "currentsalary", "ctc", "annualsalary", "currentctcinlacs"},
    "notice_period_days": {"noticeperiod", "notice", "noticeperioddays"},
    "education": {"education", "qualification", "highestqualification", "degree", "ugcourse", "pgcourse"},
    "summary": {"summary", "profilesummary", "resumeheadline", "headline", "profile"},
}
_HEADER_LOOKUP = {syn: field_ for field_, syns in COLUMN_SYNONYMS.items() for syn in syns}


def _header_key(value) -> str:
    return re.sub(r"[^a-z]", "", str(value or "").lower())


def _rows_from_csv(data: bytes) -> list[list[str]]:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    try:
        return list(islice(csv.reader(io.StringIO(text, newline=None), dialect), MAX_IMPORT_ROWS * 2))
    except csv.Error as exc:
        raise AppError("Could not read this CSV file. Open it in Excel and save it again.", code="unreadable_file") from exc


def _rows_from_xlsx(data: bytes) -> list[list]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        rows = [list(r) for r in islice(wb.worksheets[0].iter_rows(max_col=100, values_only=True), MAX_IMPORT_ROWS * 2)]
        wb.close()
    except Exception as exc:
        raise AppError("Could not read this Excel file. Save it as .xlsx and try again.", code="unreadable_file") from exc
    return rows


def parse_portal_file(filename: str, data: bytes, skills: Iterable[tuple[str, list[str]]]) -> tuple[list[dict], list[dict]]:
    """Return (candidates, errors). Columns are matched by common header names."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == "xls":
        raise AppError("Old .xls files aren't supported - open it in Excel and save as .xlsx.", code="invalid_file_type")
    if ext not in IMPORT_EXTENSIONS:
        raise AppError("Import files must be CSV or Excel (.xlsx).", code="invalid_file_type")
    rows = _rows_from_csv(data) if ext == "csv" else _rows_from_xlsx(data)
    rows = [r for r in rows if any(str(c or "").strip() for c in r)]
    if not rows:
        raise AppError("The file is empty.", code="empty_file")
    header = [_HEADER_LOOKUP.get(_header_key(h)) for h in rows[0]]
    if not {"full_name", "email", "phone"} & set(header):
        raise AppError("No name, email or phone column found. Check the first row has column headings.", code="no_columns")
    skills = list(skills)
    out, errors = [], []
    for i, row in enumerate(rows[1:MAX_IMPORT_ROWS + 1], start=2):
        rec = {}
        for key, value in zip(header, row):
            if key and value not in (None, ""):
                rec[key] = value
        name = str(rec.get("full_name", "")).strip()
        email = normalize_email(rec.get("email"))
        phone = normalize_phone(rec.get("phone"))
        if not (name or email or phone):
            continue
        if not (email or phone):
            errors.append({"row": i, "error": "No email or phone - can't identify the candidate"})
            continue
        skill_list = re.split(r"[,;|/\n]", str(rec.get("skills", "")))
        summary = str(rec.get("summary", ""))
        text = " ".join(str(v) for v in rec.values())
        out.append({
            "row": i,
            "full_name": name.title() if name.isupper() or name.islower() else (name or (email or "").split("@")[0].replace(".", " ").title()),
            "email": email,
            "phone": phone,
            "location": normalize_city(str(rec["location"])) if rec.get("location") else None,
            "total_experience": parse_experience(rec.get("total_experience")),
            "skills": canonical_skills([*skill_list, *find_skills(summary, skills)], skills),
            "current_title": str(rec.get("current_title", "")).strip()[:150] or None,
            "current_company": str(rec.get("current_company", "")).strip()[:150] or None,
            "expected_salary": parse_salary(rec.get("expected_salary")),
            "current_salary": parse_salary(rec.get("current_salary")),
            "notice_period_days": parse_notice(rec.get("notice_period_days")),
            "education": education_from_text(str(rec.get("education", ""))) or ([str(rec["education"])[:80]] if rec.get("education") else []),
            "resume_text": text[:MAX_TEXT_CHARS],
        })
    return out, errors
