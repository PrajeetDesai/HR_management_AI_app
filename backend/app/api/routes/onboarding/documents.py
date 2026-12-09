"""Joiner documents (2.1): upload -> text extraction -> automatic checks -> HR marks Verified or Rejected."""
from __future__ import annotations

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse

from app.api.deps import DB, UPLOAD_BODY
from app.api.routes.onboarding.common import (
    CanCreate, CanUpdate, CanView, document_out, get_joiner, get_or_404, joiner_out, opens_documents,
)
from app.core.errors import NotFoundError, PermissionDeniedError
from app.models.onboarding import OnboardingDocument
from app.models.user import User
from app.schemas.common import Message
from app.schemas.onboarding import DocTypeName, DocumentOut, DocumentReview, JoinerOut
from app.services import audit, documents
from app.services.onboarding import verification, workflow

router = APIRouter(prefix="/onboarding")


@router.get("/ocr-status", summary="Whether OCR (Tesseract) is available on this server")
def ocr_status(_: User = CanView):
    return verification.ocr_status()


@router.post("/{onboarding_id}/documents", response_model=DocumentOut, status_code=201,
             summary="Upload a document; text is extracted and checked against the joiner's details", max_body_size=UPLOAD_BODY)
def upload_document(onboarding_id: int, db: DB, user: User = CanCreate, file: UploadFile = File(...),
                    doc_type: DocTypeName = Form(...)):
    onb = get_joiner(db, user, onboarding_id)
    workflow.ensure_in_progress(onb)
    doc = workflow.add_document(db, onb, stream=file.file, filename=file.filename or "document", doc_type=doc_type, actor=user)
    db.commit()
    db.refresh(doc)
    return document_out(doc, full=opens_documents(db, user))


def _document(db, user: User, doc_id: int) -> OnboardingDocument:
    doc = get_or_404(db, OnboardingDocument, doc_id, "Document")
    try:
        get_joiner(db, user, doc.onboarding_id)
    except NotFoundError as exc:
        raise NotFoundError("Document not found") from exc
    return doc


@router.post("/documents/{doc_id}/review", response_model=JoinerOut, summary="Mark a document Verified or Rejected (HR decision)")
def review(doc_id: int, body: DocumentReview, db: DB, user: User = CanUpdate):
    doc = _document(db, user, doc_id)
    workflow.ensure_in_progress(doc.onboarding)
    workflow.review_document(doc, body.decision, body.note, user)
    db.commit()
    onb = get_joiner(db, user, doc.onboarding_id)
    db.refresh(onb)
    return joiner_out(db, user, onb)


@router.post("/{onboarding_id}/documents/recheck", response_model=JoinerOut, summary="Re-run the automatic checks")
def recheck(onboarding_id: int, db: DB, user: User = CanUpdate):
    onb = get_joiner(db, user, onboarding_id)
    workflow.recheck(onb)
    db.commit()
    db.refresh(onb)
    return joiner_out(db, user, onb)


@router.get("/documents/{doc_id}/download", response_class=FileResponse)
def download(doc_id: int, db: DB, user: User = CanView):
    if not opens_documents(db, user):
        raise PermissionDeniedError("Only HR can open a joiner's documents.")
    doc = _document(db, user, doc_id)
    path = documents.open_path(doc)
    audit.log_event(db, "download", "onb_documents", doc.id)
    db.commit()
    return FileResponse(path, media_type=doc.content_type, filename=doc.original_filename, headers={"Cache-Control": "no-store"})


@router.delete("/documents/{doc_id}", response_model=Message)
def delete_document(doc_id: int, db: DB, user: User = CanUpdate):
    doc = _document(db, user, doc_id)
    workflow.ensure_in_progress(doc.onboarding)
    documents.delete_file(doc)
    db.delete(doc)
    db.commit()
    return Message(detail="Document deleted")
