"""
Approval-engine hooks for recruitment.

requisition     (HR -> Admin)               approved -> job becomes Open
offer_approval  (Hiring manager -> Admin)   approved -> offer can be sent

Rejected or withdrawn requests put the job/offer back so it can be edited
and resubmitted.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.approval import ApprovalRequest, ApprovalStatus
from app.models.recruitment import Job, JobStatus, Offer, OfferStatus
from app.services import approval_engine as approvals
from app.services import notifications


@approvals.on_decision("requisition", "job")
def _requisition_decided(db: Session, request: ApprovalRequest) -> None:
    job = db.get(Job, int(request.entity_id))
    if job is None or job.approval_request_id != request.id:
        return
    job.status = {ApprovalStatus.APPROVED: JobStatus.OPEN, ApprovalStatus.REJECTED: JobStatus.REJECTED}.get(
        request.status, JobStatus.DRAFT)
    if request.status == ApprovalStatus.APPROVED:
        targets = {job.created_by_id, job.hiring_manager_id} - {None, request.requested_by_id}
        notifications.notify(db, targets, f"Job open: {job.title}", f"The requisition {job.code} was approved and is now open.",
                             link=f"/recruitment/jobs/{job.id}", category="success")
    db.flush()


@approvals.on_decision("offer_approval", "offer")
def _offer_decided(db: Session, request: ApprovalRequest) -> None:
    offer = db.get(Offer, int(request.entity_id))
    if offer is None or offer.approval_request_id != request.id:
        return
    offer.status = {ApprovalStatus.APPROVED: OfferStatus.APPROVED, ApprovalStatus.REJECTED: OfferStatus.REJECTED}.get(
        request.status, OfferStatus.DRAFT)
    db.flush()
