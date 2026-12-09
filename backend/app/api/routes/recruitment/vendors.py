"""Vendor (recruitment agency) coordination: details, contacts, submitted candidates, notes."""
from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import DB
from app.api.routes.recruitment.common import CanCreate, CanDelete, CanUpdate, CanView, candidate_out, get_or_404
from app.core.errors import ConflictError
from app.models.recruitment import Application, Candidate, Stage, Vendor, VendorContact, VendorNote
from app.models.user import User
from app.schemas.common import Message
from app.schemas.recruitment import (
    VendorContactIn, VendorContactOut, VendorDetail, VendorIn, VendorNoteIn, VendorNoteOut, VendorOut, VendorUpdate,
)

router = APIRouter()


def _counts(db, vendor_id: int) -> tuple[int, int]:
    total = db.scalar(select(func.count()).select_from(Candidate).where(Candidate.vendor_id == vendor_id)) or 0
    hired = db.scalar(select(func.count()).select_from(Application).join(Candidate, Application.candidate_id == Candidate.id)
                      .where(Candidate.vendor_id == vendor_id, Application.stage == Stage.JOINED)) or 0
    return total, hired


def _out(db, v: Vendor, model=VendorOut):
    out = model.model_validate(v)
    out.candidate_count, out.hired_count = _counts(db, v.id)
    return out


@router.get("/vendors", response_model=list[VendorOut])
def list_vendors(db: DB, _: User = CanView):
    return [_out(db, v) for v in db.scalars(select(Vendor).order_by(Vendor.name)).unique()]


@router.post("/vendors", response_model=VendorOut, status_code=201)
def create_vendor(body: VendorIn, db: DB, _: User = CanCreate):
    if db.scalar(select(Vendor.id).where(func.lower(Vendor.name) == body.name.lower())):
        raise ConflictError("A vendor with this name already exists.")
    v = Vendor(**body.model_dump())
    db.add(v)
    db.commit()
    return _out(db, v)


@router.get("/vendors/{vendor_id}", response_model=VendorDetail)
def get_vendor(vendor_id: int, db: DB, _: User = CanView):
    return _out(db, get_or_404(db, Vendor, vendor_id, "Vendor"), VendorDetail)


@router.patch("/vendors/{vendor_id}", response_model=VendorOut)
def update_vendor(vendor_id: int, body: VendorUpdate, db: DB, _: User = CanUpdate):
    v = get_or_404(db, Vendor, vendor_id, "Vendor")
    for k, val in body.model_dump(exclude_unset=True).items():
        setattr(v, k, val)
    db.commit()
    return _out(db, v)


@router.delete("/vendors/{vendor_id}", response_model=Message, summary="Delete a vendor (their candidates are kept)")
def delete_vendor(vendor_id: int, db: DB, _: User = CanDelete):
    db.delete(get_or_404(db, Vendor, vendor_id, "Vendor"))
    db.commit()
    return Message(detail="Vendor deleted")


@router.get("/vendors/{vendor_id}/candidates")
def vendor_candidates(vendor_id: int, db: DB, user: User = CanView):
    get_or_404(db, Vendor, vendor_id, "Vendor")
    rows = db.scalars(select(Candidate).where(Candidate.vendor_id == vendor_id).order_by(Candidate.created_at.desc())).unique().all()
    out = []
    for c in rows:
        stages = list(db.scalars(select(Application.stage).where(Application.candidate_id == c.id)))
        out.append({"candidate": candidate_out(db, user, c), "stages": stages})
    return out


@router.post("/vendors/{vendor_id}/contacts", response_model=VendorContactOut, status_code=201)
def add_contact(vendor_id: int, body: VendorContactIn, db: DB, _: User = CanUpdate):
    get_or_404(db, Vendor, vendor_id, "Vendor")
    c = VendorContact(vendor_id=vendor_id, **body.model_dump())
    db.add(c)
    db.commit()
    return c


@router.delete("/vendor-contacts/{contact_id}", response_model=Message)
def delete_contact(contact_id: int, db: DB, _: User = CanUpdate):
    db.delete(get_or_404(db, VendorContact, contact_id, "Contact"))
    db.commit()
    return Message(detail="Contact removed")


@router.post("/vendors/{vendor_id}/notes", response_model=VendorNoteOut, status_code=201)
def add_note(vendor_id: int, body: VendorNoteIn, db: DB, user: User = CanCreate):
    get_or_404(db, Vendor, vendor_id, "Vendor")
    n = VendorNote(vendor_id=vendor_id, body=body.body, author_id=user.id)
    db.add(n)
    db.commit()
    db.refresh(n)
    return n
