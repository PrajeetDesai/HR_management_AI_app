"""Offers: editable template, letter PDF, approval (offer_approval workflow), release and response."""
from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import DB
from app.api.routes.recruitment.common import CanUpdate, CanView, can, get_or_404, is_hiring_manager, is_recruiter
from app.core.config import settings
from app.core.errors import AppError, ConflictError
from app.core.permissions import Action
from app.db.base import utcnow
from app.models.approval import ApprovalStatus
from app.models.recruitment import Application, ApplicationStageHistory, CommunicationLog, Offer, OfferStatus, Stage
from app.models.user import User
from app.schemas.recruitment import OfferIn, OfferOut, OfferResponse, OfferTemplateIn, OfferUpdate, SendOffer
from app.services import approval_engine as approvals
from app.services import documents, notifications
from app.services.recruitment import offers as offer_svc
from app.services.recruitment import pipeline

router = APIRouter()
EDITABLE = (OfferStatus.DRAFT, OfferStatus.REJECTED)
OPEN_OFFERS = (OfferStatus.DRAFT, OfferStatus.PENDING_APPROVAL, OfferStatus.APPROVED, OfferStatus.SENT, OfferStatus.REJECTED)


@router.get("/offer-template", summary="The default offer letter template and its placeholders")
def get_template(db: DB, _: User = CanView):
    tpl = offer_svc.default_template(db)
    db.commit()
    return {"body": tpl.body, "placeholders": offer_svc.PLACEHOLDERS}


@router.put("/offer-template")
def put_template(body: OfferTemplateIn, db: DB, _: User = CanUpdate):
    tpl = offer_svc.default_template(db)
    tpl.body = body.body
    db.commit()
    return {"body": tpl.body, "placeholders": offer_svc.PLACEHOLDERS}


@router.get("/applications/{application_id}/offers", response_model=list[OfferOut])
def list_offers(application_id: int, db: DB, user: User = CanView):
    """Offers show the salary: HR with view_sensitive, and the hiring manager (who approves them)."""
    app = get_or_404(db, Application, application_id, "Application")
    if not (is_hiring_manager(user, app.job) or (is_recruiter(db, user) and can(db, user, Action.VIEW_SENSITIVE))):
        return []
    return db.scalars(select(Offer).where(Offer.application_id == application_id).order_by(Offer.created_at.desc())).unique().all()


@router.post("/applications/{application_id}/offers", response_model=OfferOut, status_code=201,
             summary="Create an offer (moves the candidate to the Offer stage)")
def create_offer(application_id: int, body: OfferIn, db: DB, user: User = CanUpdate):
    app = get_or_404(db, Application, application_id, "Application")
    if app.stage in (Stage.REJECTED, Stage.JOINED):
        raise AppError("Reopen the application before making an offer.", code="bad_stage")
    if db.scalar(select(Offer.id).where(Offer.application_id == app.id, Offer.status.in_(OPEN_OFFERS))):
        raise ConflictError("There is already an open offer for this candidate. Withdraw it first.")
    text = body.body or offer_svc.default_template(db).body
    offer = Offer(application_id=app.id, designation=body.designation, annual_ctc=body.annual_ctc, joining_date=body.joining_date,
                  expires_on=body.expires_on, body=text, status=OfferStatus.DRAFT, created_by_id=user.id)
    db.add(offer)
    db.flush()
    if app.stage != Stage.OFFER:
        pipeline.move(db, app, Stage.OFFER, user, note="Offer drafted")
    db.commit()
    db.refresh(offer)
    return offer


@router.patch("/offers/{offer_id}", response_model=OfferOut)
def update_offer(offer_id: int, body: OfferUpdate, db: DB, _: User = CanUpdate):
    offer = get_or_404(db, Offer, offer_id, "Offer")
    if offer.status not in EDITABLE:
        raise AppError("This offer is locked while it is in approval or after approval.", code="locked")
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is not None or k == "expires_on":
            setattr(offer, k, v)
    if offer.expires_on and offer.expires_on > offer.joining_date:
        raise AppError("The offer should expire before the joining date.", code="bad_dates")
    db.commit()
    db.refresh(offer)
    return offer


@router.post("/offers/{offer_id}/pdf", response_model=OfferOut, summary="Generate the offer letter PDF into the candidate's documents")
def generate_pdf(offer_id: int, db: DB, user: User = CanUpdate):
    offer = get_or_404(db, Offer, offer_id, "Offer")
    offer_svc.save_pdf(db, offer, hr_name=user.full_name, actor_id=user.id)
    db.commit()
    db.refresh(offer)
    return offer


@router.post("/offers/{offer_id}/submit", response_model=OfferOut, summary="Send for approval (hiring manager -> admin)")
def submit_offer(offer_id: int, db: DB, user: User = CanUpdate):
    offer = get_or_404(db, Offer, offer_id, "Offer")
    if offer.status not in EDITABLE:
        raise AppError(f"This offer is already {offer.status.replace('_', ' ')}.", code="bad_status")
    app = offer.application
    offer_svc.save_pdf(db, offer, hr_name=user.full_name, actor_id=user.id)  # approvers see the exact letter
    req = approvals.submit(
        db, "offer_approval", requester=user, entity_type="offer", entity_id=offer.id,
        title=f"Offer: {app.candidate.full_name} - {offer.designation}",
        payload={"candidate": app.candidate.full_name, "job": f"{app.job.code} {app.job.title}", "designation": offer.designation,
                 "annual_ctc": offer_svc.inr(offer.annual_ctc), "joining_date": offer.joining_date.isoformat(),
                 "budget": f"{offer_svc.inr(app.job.salary_min)} - {offer_svc.inr(app.job.salary_max)}"},
        approver_context={"hiring_manager": app.job.hiring_manager_id},
    )
    offer.approval_request_id = req.id
    offer.status = OfferStatus.APPROVED if req.status == ApprovalStatus.APPROVED else OfferStatus.PENDING_APPROVAL
    db.commit()
    db.refresh(offer)
    return offer


@router.post("/offers/{offer_id}/send", response_model=OfferOut, summary="Email the approved offer letter to the candidate")
def send_offer(offer_id: int, body: SendOffer, db: DB, user: User = CanUpdate):
    offer = get_or_404(db, Offer, offer_id, "Offer")
    if offer.status not in (OfferStatus.APPROVED, OfferStatus.SENT):
        raise AppError("Offers can be sent only after approval.", code="not_approved")
    cand = offer.application.candidate
    if not cand.email:
        raise AppError("This candidate has no email address.", code="no_email")
    if offer.document is None:
        offer_svc.save_pdf(db, offer, hr_name=user.full_name, actor_id=user.id)
        db.refresh(offer)
    pdf = documents.read_bytes(offer.document.stored_filename)
    subject = body.subject or f"Offer of employment - {offer.designation} at {settings.company_name}"
    message = body.message or (f"Dear {cand.full_name.split()[0]},\n\nPlease find attached your offer letter for the position of "
                               f"{offer.designation}. Kindly reply to confirm your acceptance.\n\nWarm regards,\n{user.full_name}\n{settings.company_name}")
    notifications.queue_email(db, notifications.Email(
        to=cand.email, subject=subject, text=message, html=notifications.render_email_html(subject, message, None),
        attachments=(notifications.Attachment(offer.document.original_filename, pdf, "application/pdf"),)))
    db.add(CommunicationLog(candidate_id=cand.id, application_id=offer.application_id, kind="offer", subject=subject,
                            body=message, sent_by_id=user.id))
    offer.status = OfferStatus.SENT
    offer.sent_at = utcnow()
    db.commit()
    db.refresh(offer)
    return offer


@router.post("/offers/{offer_id}/respond", response_model=OfferOut, summary="Record the candidate's decision")
def respond(offer_id: int, body: OfferResponse, db: DB, user: User = CanUpdate):
    offer = get_or_404(db, Offer, offer_id, "Offer")
    if offer.status != OfferStatus.SENT:
        raise AppError("Record a response only after the offer has been sent.", code="not_sent")
    offer.status = OfferStatus(body.decision)
    offer.responded_at = utcnow()
    app = offer.application
    db.add(ApplicationStageHistory(application_id=app.id, from_stage=app.stage, to_stage=app.stage, changed_by_id=user.id,
                                   note=f"Offer {body.decision}" + (f": {body.note}" if body.note else "")))
    db.commit()
    db.refresh(offer)
    return offer


@router.post("/offers/{offer_id}/withdraw", response_model=OfferOut)
def withdraw(offer_id: int, db: DB, user: User = CanUpdate):
    offer = get_or_404(db, Offer, offer_id, "Offer")
    if offer.status in (OfferStatus.ACCEPTED, OfferStatus.DECLINED, OfferStatus.WITHDRAWN):
        raise AppError(f"This offer is already {offer.status}.", code="bad_status")
    if offer.status == OfferStatus.PENDING_APPROVAL and offer.approval_request_id:
        approvals.cancel(db, offer.approval_request_id, user)
    offer.status = OfferStatus.WITHDRAWN
    db.commit()
    db.refresh(offer)
    return offer
