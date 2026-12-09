"""Shared helpers for the onboarding API: permission guards, lookups and serialisers."""
from __future__ import annotations

from fastapi import Depends
from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.encryption import mask_aadhaar, mask_pan
from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module
from app.models.onboarding import DocStatus, DocType, InductionSession, Onboarding, OnboardingDocument, TaskCategory
from app.models.user import User
from app.schemas.onboarding import (
    Attendee, DocumentOut, InductionSlot, JoinerListItem, JoinerOut, RequiredDoc, SessionOut, TaskOut,
)
from app.services.access_scope import visible_employee_ids
from app.services.onboarding import verification, workflow
from app.services.permissions import has_permission

M = Module.ONBOARDING
CanView = Depends(require_permission(M, Action.VIEW))
CanCreate = Depends(require_permission(M, Action.CREATE))
CanUpdate = Depends(require_permission(M, Action.UPDATE))
CanDelete = Depends(require_permission(M, Action.DELETE))

STEP_LABELS = dict(workflow.STEPS)


def can(db: Session, user: User, action: Action, module: Module = M) -> bool:
    return has_permission(db, user.role, module, action)


def scoped(db: Session, user: User, stmt: Select) -> Select:
    """HR sees every joiner; others only those they are the technical lead for, or who join their reporting line."""
    if can(db, user, Action.UPDATE):
        return stmt
    line = visible_employee_ids(db, user) or {-1}
    return stmt.where(or_(Onboarding.technical_lead_id == user.id, Onboarding.manager_id.in_(line), Onboarding.employee_id.in_(line)))


def get_joiner(db: Session, user: User, onboarding_id: int) -> Onboarding:
    onb = db.get(Onboarding, onboarding_id)
    if onb is None or db.scalar(scoped(db, user, select(Onboarding.id).where(Onboarding.id == onboarding_id))) is None:
        raise NotFoundError("Joiner not found")
    return onb


def get_or_404(db: Session, model, obj_id: int, label: str):
    obj = db.get(model, obj_id)
    if obj is None:
        raise NotFoundError(f"{label} not found")
    return obj


def can_edit_technical(db: Session, user: User, onb: Onboarding) -> bool:
    """HR (update permission) or the joiner's assigned technical lead."""
    return can(db, user, Action.UPDATE) or (onb.technical_lead_id == user.id and can(db, user, Action.VIEW))


def require_technical(db: Session, user: User, onb: Onboarding) -> None:
    if not can_edit_technical(db, user, onb):
        raise PermissionDeniedError("Only HR or the assigned technical lead can update technical validation.")


def opens_documents(db: Session, user: User) -> bool:
    """Identity documents and the text read from them: HR only (DPDP minimum access)."""
    return can(db, user, Action.VIEW_SENSITIVE)


def document_out(doc: OnboardingDocument, *, full: bool = True) -> DocumentOut:
    preview = verification.mask_ids(doc.extracted_text[:800]) if full and doc.extracted_text else None
    return DocumentOut(
        id=doc.id, doc_type=doc.doc_type, label=workflow.DOC_LABELS.get(DocType(doc.doc_type), doc.doc_type),
        original_filename=doc.original_filename, content_type=doc.content_type, size_bytes=doc.size_bytes,
        extraction_method=doc.extraction_method, extraction_note=doc.extraction_note, checks=(doc.checks or []) if full else [],
        suggestion=verification.summarize(doc.checks or []), text_preview=preview, can_open=full, status=doc.status,
        review_note=doc.review_note, reviewed_by=doc.reviewed_by, reviewed_at=doc.reviewed_at, created_at=doc.created_at,
    )


def _required(onb: Onboarding) -> list[RequiredDoc]:
    out = []
    for t in workflow.required_documents(onb):
        docs = [d for d in onb.documents if d.doc_type == t]
        status = ("verified" if any(d.status == DocStatus.VERIFIED for d in docs)
                  else "uploaded" if any(d.status == DocStatus.PENDING for d in docs)
                  else "rejected" if docs else "missing")
        out.append(RequiredDoc(doc_type=t, label=workflow.DOC_LABELS[DocType(t)], status=status))
    return out


def list_item(onb: Onboarding) -> JoinerListItem:
    p = workflow.progress(onb)
    pending = [d for d in onb.documents if d.status == DocStatus.PENDING]
    return JoinerListItem(
        id=onb.id, full_name=onb.full_name, designation=onb.designation, department=onb.department, joining_date=onb.joining_date,
        status=onb.status, percent=p["percent"], current_step=p["current_step"], current_step_label=STEP_LABELS[p["current_step"]],
        employee=onb.employee, manager=onb.manager, documents_to_review=len(pending),
        flagged_documents=sum(1 for d in pending if verification.summarize(d.checks or []) == "mismatch"),
        missing_documents=len(workflow.missing_documents(onb)), from_recruitment=onb.application_id is not None,
    )


def joiner_out(db: Session, user: User, onb: Onboarding, *, reveal: bool = False) -> JoinerOut:
    p = workflow.progress(onb)
    sensitive = opens_documents(db, user)
    tasks = sorted(onb.tasks, key=lambda t: (t.category != TaskCategory.TECHNICAL, t.sort_order, t.id))
    induction = sorted((InductionSlot(session_id=a.session.id, title=a.session.title, starts_at=a.session.starts_at,
                                      ends_at=a.session.ends_at, location=a.session.location, attended=a.attended)
                        for a in onb.attendance), key=lambda s: s.starts_at)
    return JoinerOut(
        id=onb.id, full_name=onb.full_name, email=onb.email, phone=onb.phone, gender=onb.gender if sensitive else None,
        date_of_birth=onb.date_of_birth if sensitive else None,
        aadhaar_number=onb.aadhaar_number if reveal else mask_aadhaar(onb.aadhaar_number),
        pan_number=onb.pan_number if reveal else mask_pan(onb.pan_number),
        annual_ctc=onb.annual_ctc if reveal else ("••••••" if onb.annual_ctc else None),
        sensitive_masked=not reveal, designation=onb.designation, department=onb.department, joining_date=onb.joining_date,
        requires_experience_letter=onb.requires_experience_letter, status=onb.status, completed_at=onb.completed_at,
        welcome_sent_at=onb.welcome_sent_at, percent=p["percent"], current_step=p["current_step"], steps=p["steps"],
        required_documents=_required(onb), documents=[document_out(d, full=sensitive) for d in onb.documents],
        tasks=[TaskOut.model_validate(t) for t in tasks], induction=induction, technical_lead=onb.technical_lead,
        tech_result=onb.tech_result, tech_remarks=onb.tech_remarks, tech_reviewed_at=onb.tech_reviewed_at,
        can_edit_technical=can_edit_technical(db, user, onb), project=onb.project, site=onb.site, manager=onb.manager,
        employee=onb.employee, has_login=onb.user_id is not None, application_id=onb.application_id,
        candidate_id=onb.candidate_id, created_at=onb.created_at,
    )


def session_out(s: InductionSession, only: set[int] | None = None) -> SessionOut:
    """`only`: the joiners this user may see (None = all, e.g. HR and the session's facilitator)."""
    return SessionOut(id=s.id, title=s.title, description=s.description, starts_at=s.starts_at, ends_at=s.ends_at,
                      location=s.location, facilitator=s.facilitator,
                      attendees=sorted((Attendee(onboarding_id=a.onboarding_id, full_name=a.onboarding.full_name,
                                                 designation=a.onboarding.designation, attended=a.attended)
                                        for a in s.attendance if only is None or a.onboarding_id in only),
                                       key=lambda x: x.full_name))
