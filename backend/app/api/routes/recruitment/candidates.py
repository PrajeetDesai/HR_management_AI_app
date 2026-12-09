"""Candidate database: search, add, bulk resume upload, portal import, export, documents, skills list."""
from __future__ import annotations

import csv
import io

from fastapi import APIRouter, File, Form, Query, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import String, cast, func, or_, select

from app.api.deps import DB, UPLOAD_BODY
from app.api.routes.recruitment.common import (
    CanCreate, CanDelete, CanExport, CanUpdate, CanView, application_outs, can, candidate_out, candidate_outs, get_or_404, hires_candidate,
    skill_dictionary, works_with_candidate,
)
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.permissions import Action
from app.db.base import utcnow
from app.models.recruitment import Application, Candidate, CandidateDocument, CommunicationLog, Job, SkillDictionary, Vendor
from app.models.user import User
from app.schemas.common import Message, Page
from app.schemas.recruitment import (
    CandidateDocumentOut, CandidateIn, CandidateOut, CandidateUpdate, CommunicationOut, ImportSummary, SkillIn, SkillOut,
)
from app.services import audit, documents
from app.services.exports import safe_row
from app.services import privacy
from app.services.recruitment import parsing, pipeline, scoring
from app.services.search import contains, words

router = APIRouter()
MAX_RESUMES_PER_UPLOAD = 25
BULK_BODY = min(MAX_RESUMES_PER_UPLOAD * UPLOAD_BODY, 100 * 1024 * 1024)


# ---- De-duplication --------------------------------------------------------
def find_duplicate(db, email: str | None, phone: str | None) -> Candidate | None:
    conds = []
    if email:
        conds.append(Candidate.email == email)
    if phone:
        conds.append(Candidate.phone == phone)
    return db.scalar(select(Candidate).where(or_(*conds))) if conds else None


def merge_into(existing: Candidate, data: dict) -> None:
    """Fill missing fields and union skills/education; never overwrite what HR already has."""
    for key in ("full_name", "email", "phone", "location", "current_title", "current_company", "total_experience",
                "expected_salary", "current_salary", "notice_period_days"):
        if data.get(key) not in (None, "") and getattr(existing, key) in (None, ""):
            setattr(existing, key, data[key])
    for key in ("skills", "education"):
        merged = list(getattr(existing, key) or [])
        for v in data.get(key) or []:
            if v.lower() not in {m.lower() for m in merged}:
                merged.append(v)
        setattr(existing, key, merged)
    if data.get("resume_text") and len(data["resume_text"]) > len(existing.resume_text or ""):
        existing.resume_text = data["resume_text"]


def upsert_candidate(db, data: dict, *, source: str, source_detail: str | None, vendor_id: int | None,
                     user: User, batch: dict) -> tuple[Candidate, bool]:
    """Create or merge (by email/phone, within the database and within this batch). Returns (candidate, created)."""
    email, phone = data.get("email"), data.get("phone")
    keys = ([f"e:{email}"] if email else []) + ([f"p:{phone}"] if phone else [])
    key_hits = [batch[k] for k in keys if k in batch]
    existing = key_hits[0] if key_hits else find_duplicate(db, email, phone)
    if existing:
        merge_into(existing, data)
        cand, created = existing, False
    else:
        fields = {k: data.get(k) for k in ("full_name", "email", "phone", "location", "current_title", "current_company",
                                            "total_experience", "expected_salary", "current_salary", "notice_period_days")}
        fields["full_name"] = (fields["full_name"] or "Unnamed candidate")[:150]
        cand = Candidate(**fields, skills=data.get("skills") or [], education=data.get("education") or [],
                         resume_text=data.get("resume_text") or "", source=source, source_detail=source_detail,
                         vendor_id=vendor_id, created_by_id=user.id)
        db.add(cand)
        created = True
    db.flush()
    if email:
        batch[f"e:{email}"] = cand
    if phone:
        batch[f"p:{phone}"] = cand
    return cand, created


def _vendor_or_none(db, vendor_id: int | None) -> int | None:
    if vendor_id and not db.get(Vendor, vendor_id):
        raise NotFoundError("Vendor not found")
    return vendor_id or None


def _job_for_import(db, job_id: int | None) -> Job | None:
    if not job_id:
        return None
    job = db.get(Job, job_id)
    if job is None:
        raise NotFoundError("Job not found")
    return job


def _attach_to_job(db, job: Job | None, candidates: list[Candidate], user: User) -> int:
    if job is None:
        return 0
    added = []
    for c in dict.fromkeys(candidates):
        if not db.scalar(select(Application.id).where(Application.job_id == job.id, Application.candidate_id == c.id)):
            added.append(pipeline.add_to_job(db, job, c.id, user, "Imported"))
    if added:
        results = scoring.score_candidates(job, [a.candidate for a in added], skill_dictionary(db))
        for a in added:
            a.score, a.score_details, a.scored_at = results[a.candidate_id].score, results[a.candidate_id].details, utcnow()
    return len(added)


# ---- Search & CRUD ------------------------------------------------------------
SORTS = {"name": Candidate.full_name, "experience": Candidate.total_experience, "created_at": Candidate.created_at}


@router.get("/candidates", response_model=Page[CandidateOut])
def list_candidates(db: DB, user: User = CanView, q: str | None = Query(None, max_length=100),
                    source: str | None = Query(None, max_length=30), vendor_id: int | None = None,
                    location: str | None = Query(None, max_length=120),
                    min_experience: float | None = Query(None, ge=0, le=60), skill: str | None = Query(None, max_length=80),
                    sort: str = Query("created_at", max_length=30), order: str = Query("desc", max_length=4),
                    page: int = Query(1, ge=1, le=1_000_000), page_size: int = Query(20, ge=1, le=100)):
    stmt = select(Candidate)
    if q:
        conds = [words(q, Candidate.full_name, Candidate.email, Candidate.current_title, Candidate.current_company,
                       Candidate.location, cast(Candidate.skills, String))]
        digits = "".join(ch for ch in q if ch.isdigit())
        if len(digits) >= 4:  # only phone-like queries search phones (a stray "2" in an email must not match every number)
            conds.append(Candidate.phone.like(f"%{digits}%"))
        stmt = stmt.where(or_(*conds))
    if skill:
        stmt = stmt.where(contains(skill, cast(Candidate.skills, String)))
    if source:
        stmt = stmt.where(Candidate.source == source)
    if vendor_id:
        stmt = stmt.where(Candidate.vendor_id == vendor_id)
    if location:
        stmt = stmt.where(contains(location, Candidate.location))
    if min_experience is not None:
        stmt = stmt.where(Candidate.total_experience >= min_experience)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    col = SORTS.get(sort, Candidate.created_at)
    stmt = stmt.order_by(col.asc() if order == "asc" else col.desc(), Candidate.id.desc())
    rows = db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).unique().all()
    return Page(items=candidate_outs(db, user, rows), total=total, page=page, page_size=page_size)


@router.post("/candidates", response_model=CandidateOut, status_code=201)
def create_candidate(body: CandidateIn, db: DB, user: User = CanCreate):
    email = parsing.normalize_email(body.email)
    phone = parsing.normalize_phone(body.phone)
    if find_duplicate(db, email, phone):
        raise ConflictError("A candidate with this email or phone already exists.")
    data = body.model_dump(exclude={"consent", "job_id", "email", "phone"})
    data["vendor_id"] = _vendor_or_none(db, body.vendor_id)
    cand = Candidate(**data, email=email, phone=phone, created_by_id=user.id, consent_at=utcnow() if body.consent else None,
                     resume_text=" ".join([body.current_title or "", *body.skills, *body.education]))
    db.add(cand)
    db.flush()
    _attach_to_job(db, _job_for_import(db, body.job_id), [cand], user)
    db.commit()
    return candidate_out(db, user, cand)


@router.get("/candidates/export", summary="Download candidates as CSV")
def export_candidates(db: DB, user: User = CanExport):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["id", "name", "email", "phone", "location", "current_title", "current_company", "experience_years",
                "skills", "education", "expected_salary", "notice_days", "source", "source_detail", "vendor", "created_at"])
    for c in db.scalars(select(Candidate).order_by(Candidate.id)).unique():
        w.writerow(safe_row([c.id, c.full_name, c.email, c.phone, c.location, c.current_title, c.current_company, c.total_experience,
                             "; ".join(c.skills or []), "; ".join(c.education or []), c.expected_salary, c.notice_period_days,
                             c.source, c.source_detail, c.vendor.name if c.vendor else "", c.created_at.date().isoformat()]))
    audit.log_event(db, "export", "rec_candidates", details={"format": "csv"})
    db.commit()
    return Response(out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="candidates.csv"', "Cache-Control": "no-store"})


@router.get("/candidates/{candidate_id}", response_model=CandidateOut)
def get_candidate(candidate_id: int, db: DB, user: User = CanView):
    return candidate_out(db, user, get_or_404(db, Candidate, candidate_id, "Candidate"))


@router.patch("/candidates/{candidate_id}", response_model=CandidateOut)
def update_candidate(candidate_id: int, body: CandidateUpdate, db: DB, user: User = CanUpdate):
    cand = get_or_404(db, Candidate, candidate_id, "Candidate")
    data = body.model_dump(exclude_unset=True)
    if "email" in data:
        data["email"] = parsing.normalize_email(data["email"])
    if "phone" in data:
        data["phone"] = parsing.normalize_phone(data["phone"])
    dup = find_duplicate(db, data.get("email"), data.get("phone"))
    if dup and dup.id != cand.id:
        raise ConflictError(f"Another candidate ({dup.full_name}) already uses this email or phone.")
    if "vendor_id" in data:
        data["vendor_id"] = _vendor_or_none(db, data["vendor_id"])
    if "consent" in data:
        consent = data.pop("consent")
        cand.consent_at = (cand.consent_at or utcnow()) if consent else None
    for k, v in data.items():
        if v is not None or k not in ("full_name", "skills", "education"):  # these can be changed but not cleared
            setattr(cand, k, v)
    db.commit()
    return candidate_out(db, user, cand)


@router.delete("/candidates/{candidate_id}", response_model=Message, summary="Delete a candidate and their files (DPDP erasure)")
def delete_candidate(candidate_id: int, db: DB, _: User = CanDelete):
    cand = get_or_404(db, Candidate, candidate_id, "Candidate")
    if privacy.joiner_for_candidate(db, cand.id):
        raise AppError("This candidate has joined. Use a data erasure request for the employee instead.", code="joined")
    privacy.erase_candidate(db, cand)
    db.commit()
    return Message(detail="Candidate deleted")


# ---- Bulk resume upload & portal import -------------------------------------------
@router.post("/candidates/upload-resumes", response_model=ImportSummary, summary="Bulk upload resumes (PDF/DOCX/TXT)",
             max_body_size=BULK_BODY)
def upload_resumes(db: DB, user: User = CanCreate, files: list[UploadFile] = File(...), job_id: int | None = Form(None),
                   vendor_id: int | None = Form(None), source_detail: str | None = Form(None, max_length=120)):
    if len(files) > MAX_RESUMES_PER_UPLOAD:
        raise AppError(f"Upload at most {MAX_RESUMES_PER_UPLOAD} resumes at a time.", code="too_many_files")
    job = _job_for_import(db, job_id)
    vendor = _vendor_or_none(db, vendor_id)
    dictionary = skill_dictionary(db)
    batch: dict = {}
    created = merged = 0
    failed, touched = [], []
    for up in files:
        name = up.filename or "resume"
        stored = None
        try:
            # Validate + store, then parse. Nothing is written to the DB until parsing succeeded.
            stored = documents.store_stream(up.file, name, allowed=parsing.RESUME_EXTENSIONS)
            data = documents.read_bytes(stored.stored_filename)
            parsed = parsing.parse_resume(parsing.extract_text(stored.original_filename, data), dictionary, filename=stored.original_filename)
            if not (parsed.email or parsed.phone):
                raise AppError("No email or phone found in the resume - add the candidate manually.", code="no_contact")
        except AppError as exc:
            if stored:
                documents.delete_file(stored)  # don't keep files we couldn't use
            failed.append({"file": name, "error": exc.message})
            continue
        cand, is_new = upsert_candidate(db, parsed.as_dict(), source="vendor" if vendor else "resume_upload",
                                        source_detail=source_detail, vendor_id=vendor, user=user, batch=batch)
        db.add(CandidateDocument(candidate_id=cand.id, category="resume", original_filename=stored.original_filename,
                                 stored_filename=stored.stored_filename, content_type=stored.content_type,
                                 size_bytes=stored.size_bytes, sha256=stored.sha256, uploaded_by_id=user.id))
        created += is_new
        merged += not is_new
        touched.append(cand)
    added = _attach_to_job(db, job, touched, user)
    db.commit()
    return ImportSummary(created=created, merged=merged, failed=failed, candidate_ids=[c.id for c in dict.fromkeys(touched)], added_to_job=added)


@router.post("/candidates/import", response_model=ImportSummary, summary="Import a CSV/Excel export from a job portal",
             max_body_size=UPLOAD_BODY)
def import_candidates(db: DB, user: User = CanCreate, file: UploadFile = File(...), job_id: int | None = Form(None),
                      source_detail: str | None = Form(None, max_length=120), vendor_id: int | None = Form(None)):
    name = file.filename or "import.csv"
    data = documents.read_upload(file, allowed={"csv", "xlsx"})
    rows, failed = parsing.parse_portal_file(name, data, skill_dictionary(db))
    job = _job_for_import(db, job_id)
    vendor = _vendor_or_none(db, vendor_id)
    batch: dict = {}
    created = merged = 0
    touched = []
    for row in rows:
        cand, is_new = upsert_candidate(db, row, source="vendor" if vendor else "job_portal", source_detail=source_detail,
                                        vendor_id=vendor, user=user, batch=batch)
        created += is_new
        merged += not is_new
        touched.append(cand)
    added = _attach_to_job(db, job, touched, user)
    db.commit()
    return ImportSummary(created=created, merged=merged, failed=failed, candidate_ids=[c.id for c in dict.fromkeys(touched)], added_to_job=added)


# ---- Candidate applications, documents, communication -------------------------------
@router.get("/candidates/{candidate_id}/applications")
def candidate_applications(candidate_id: int, db: DB, _: User = CanView):
    get_or_404(db, Candidate, candidate_id, "Candidate")
    apps = db.scalars(select(Application).where(Application.candidate_id == candidate_id).order_by(Application.created_at.desc())).unique().all()
    return application_outs(db, apps)


def _sees_document(db, user: User, doc: CandidateDocument) -> bool:
    """Resumes: whoever works with the candidate. Offer letters (they show the salary): view_sensitive or the hiring manager."""
    if not works_with_candidate(db, user, doc.candidate_id):
        return False
    return doc.category != "offer_letter" or can(db, user, Action.VIEW_SENSITIVE) or hires_candidate(db, user, doc.candidate_id)


@router.get("/candidates/{candidate_id}/documents", response_model=list[CandidateDocumentOut])
def candidate_documents(candidate_id: int, db: DB, user: User = CanView):
    get_or_404(db, Candidate, candidate_id, "Candidate")
    docs = db.scalars(select(CandidateDocument).where(CandidateDocument.candidate_id == candidate_id)
                      .order_by(CandidateDocument.created_at.desc())).all()
    return [d for d in docs if _sees_document(db, user, d)]


@router.post("/candidates/{candidate_id}/documents", response_model=CandidateDocumentOut, status_code=201, max_body_size=UPLOAD_BODY)
def upload_candidate_document(candidate_id: int, db: DB, user: User = CanUpdate, file: UploadFile = File(...),
                              category: str = Form("other", max_length=30), reparse: bool = Form(False)):
    cand = get_or_404(db, Candidate, candidate_id, "Candidate")
    if category not in {"resume", "offer_letter", "other"}:
        raise AppError("Unknown category", code="invalid_category")
    stored = documents.store_stream(file.file, file.filename or "file")
    doc = CandidateDocument(candidate_id=cand.id, category=category, original_filename=stored.original_filename,
                            stored_filename=stored.stored_filename, content_type=stored.content_type,
                            size_bytes=stored.size_bytes, sha256=stored.sha256, uploaded_by_id=user.id)
    db.add(doc)
    if category == "resume" and reparse and stored.extension in parsing.RESUME_EXTENSIONS:
        parsed = parsing.parse_resume(parsing.extract_text(stored.original_filename, documents.read_bytes(stored.stored_filename)),
                                      skill_dictionary(db), filename=stored.original_filename)
        merge_into(cand, parsed.as_dict())
    db.commit()
    return doc


@router.get("/candidate-documents/{doc_id}/download", response_class=FileResponse)
def download_candidate_document(doc_id: int, db: DB, user: User = CanView):
    doc = get_or_404(db, CandidateDocument, doc_id, "Document")
    if not _sees_document(db, user, doc):
        raise NotFoundError("Document not found")
    path = documents.open_path(doc)
    audit.log_event(db, "download", "rec_candidate_documents", doc.id)
    db.commit()
    return FileResponse(path, media_type=doc.content_type, filename=doc.original_filename, headers={"Cache-Control": "no-store"})


@router.delete("/candidate-documents/{doc_id}", response_model=Message)
def delete_candidate_document(doc_id: int, db: DB, _: User = CanUpdate):
    doc = get_or_404(db, CandidateDocument, doc_id, "Document")
    documents.delete_file(doc)
    db.delete(doc)
    db.commit()
    return Message(detail="Document deleted")


@router.get("/candidates/{candidate_id}/communications", response_model=list[CommunicationOut])
def candidate_communications(candidate_id: int, db: DB, user: User = CanView):
    get_or_404(db, Candidate, candidate_id, "Candidate")
    if not works_with_candidate(db, user, candidate_id):
        return []
    return db.scalars(select(CommunicationLog).where(CommunicationLog.candidate_id == candidate_id)
                      .order_by(CommunicationLog.sent_at.desc())).all()


@router.post("/candidates/{candidate_id}/reparse", response_model=CandidateOut, summary="Re-extract skills with the current skills list")
def reparse(candidate_id: int, db: DB, user: User = CanUpdate):
    cand = get_or_404(db, Candidate, candidate_id, "Candidate")
    if cand.resume_text:
        found = parsing.find_skills(cand.resume_text, skill_dictionary(db))
        cand.skills = list(dict.fromkeys([*(cand.skills or []), *found]))
    db.commit()
    return candidate_out(db, user, cand)


# ---- Skills dictionary ---------------------------------------------------------------
@router.get("/skills", response_model=list[SkillOut])
def list_skills(db: DB, _: User = CanView):
    return db.scalars(select(SkillDictionary).order_by(SkillDictionary.category, SkillDictionary.name)).all()


@router.post("/skills", response_model=SkillOut, status_code=201)
def add_skill(body: SkillIn, db: DB, _: User = CanUpdate):
    if db.scalar(select(SkillDictionary.id).where(func.lower(SkillDictionary.name) == body.name.lower())):
        raise ConflictError("This skill is already in the list.")
    skill = SkillDictionary(**body.model_dump())
    db.add(skill)
    db.commit()
    return skill


@router.patch("/skills/{skill_id}", response_model=SkillOut)
def update_skill(skill_id: int, body: SkillIn, db: DB, _: User = CanUpdate):
    skill = get_or_404(db, SkillDictionary, skill_id, "Skill")
    for k, v in body.model_dump().items():
        setattr(skill, k, v)
    db.commit()
    return skill


@router.delete("/skills/{skill_id}", response_model=Message)
def delete_skill(skill_id: int, db: DB, _: User = CanUpdate):
    db.delete(get_or_404(db, SkillDictionary, skill_id, "Skill"))
    db.commit()
    return Message(detail="Skill removed")
