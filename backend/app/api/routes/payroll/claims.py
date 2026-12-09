"""Claims: reimbursements (3.6) and travel / TA-DA (3.9)."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from app.api.deps import DB, UPLOAD_BODY
from app.api.routes.payroll.common import CanCreate, CanView, check_employee, emp_mini, scope
from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.models.payroll import Claim, RequestStatus
from app.models.user import User
from app.schemas.common import LongText, SafeStr
from app.services import approval_engine as approvals
from app.services import audit, documents
from app.services.payroll import claims as svc
from app.services.payroll import statutory

router = APIRouter(prefix="/claims", tags=["Claims"])


def claim_out(c: Claim) -> dict:
    return {"id": c.id, "employee": emp_mini(c.employee), "kind": c.kind, "category": c.category, "description": c.description,
            "bill_date": c.bill_date, "amount_claimed": c.amount_claimed, "amount_eligible": c.amount_eligible, "amount_approved": c.amount_approved,
            "calculation": c.calculation or {}, "travel": c.travel, "ocr": c.ocr or {}, "has_bill": bool(c.stored_filename),
            "bill_name": c.original_filename, "status": c.status, "approval_request_id": c.approval_request_id,
            "payroll_run_id": c.payroll_run_id, "created_at": c.created_at}


@router.get("/policy", summary="Current reimbursement limits and TA/DA rates")
def policy(db: DB, _: User = CanView):
    return statutory.get(db, "claims", date.today())


@router.get("")
def list_claims(db: DB, user: User = CanView, mine: bool = True, status: str | None = None, kind: str | None = None):
    stmt = select(Claim)
    if mine:
        stmt = stmt.where(Claim.employee_id == (user.employee_id or -1))
    else:
        ids = scope(db, user)
        if ids is not None:
            stmt = stmt.where(Claim.employee_id.in_(ids or {-1}))
    if status:
        stmt = stmt.where(Claim.status == status)
    if kind:
        stmt = stmt.where(Claim.kind == kind)
    return [claim_out(c) for c in db.scalars(stmt.order_by(Claim.created_at.desc()).limit(300)).unique()]


class ReimbursementIn(BaseModel):
    category: str = Field(pattern="^(medical|internet|fuel|meals|other)$")
    amount: float = Field(gt=0, le=1_000_000)
    bill_date: date
    description: LongText = Field("", max_length=1000)


class TravelIn(BaseModel):
    destination: SafeStr = Field(min_length=2, max_length=120)
    from_date: date
    to_date: date
    city_tier: str = Field(pattern="^(A|B|C)$")
    mode: str = Field(pattern="^(bus|train|air|taxi|own_car|own_bike)$")
    distance_km: float | None = Field(None, ge=0, le=10000)
    fare: float | None = Field(None, ge=0, le=1_000_000)
    lodging: float | None = Field(None, ge=0, le=1_000_000)
    description: LongText = Field("", max_length=1000)


def _parse(model, data: dict):
    try:
        return model(**data).model_dump()
    except ValidationError as exc:
        e = exc.errors()[0]
        raise AppError(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}", code="validation_error") from exc


@router.post("/scan", summary="Read the amount and date from a bill (nothing is saved)", max_body_size=UPLOAD_BODY)
def scan(_: User = CanCreate, file: UploadFile = File(...)):
    return svc.read_bill(file.filename or "bill", documents.read_upload(file, allowed=svc.BILL_EXTENSIONS))


@router.post("/reimbursement", status_code=201, summary="Submit a reimbursement with the bill", max_body_size=UPLOAD_BODY)
def create_reimbursement(db: DB, user: User = CanCreate, category: str = Form(...), amount: float = Form(...), bill_date: date = Form(...),
                         description: str = Form("", max_length=1000), file: UploadFile | None = File(None)):
    data = _parse(ReimbursementIn, {"category": category, "amount": amount, "bill_date": bill_date, "description": description})
    if file is None:
        raise AppError("Attach the bill.", code="bill_required")
    c = svc.create_reimbursement(db, user, data, file)
    db.commit()
    db.refresh(c)
    return claim_out(c)


@router.post("/travel/preview", summary="TA/DA calculation for a trip (nothing is saved)")
def travel_preview(body: TravelIn, db: DB, _: User = CanCreate):
    return svc.travel_calc(body.model_dump(), statutory.get(db, "claims", body.to_date))


@router.post("/travel", status_code=201, summary="Submit a travel claim (TA/DA calculated by policy)", max_body_size=UPLOAD_BODY)
def create_travel(db: DB, user: User = CanCreate, destination: str = Form(..., max_length=120), from_date: date = Form(...), to_date: date = Form(...),
                  city_tier: str = Form(...), mode: str = Form(...), distance_km: float | None = Form(None), fare: float | None = Form(None),
                  lodging: float | None = Form(None), description: str = Form(""), file: UploadFile | None = File(None)):
    data = _parse(TravelIn, {"destination": destination, "from_date": from_date, "to_date": to_date, "city_tier": city_tier, "mode": mode,
                             "distance_km": distance_km, "fare": fare, "lodging": lodging, "description": description})
    c = svc.create_travel(db, user, data, file)
    db.commit()
    db.refresh(c)
    return claim_out(c)


def _get(db, user: User, claim_id: int) -> Claim:
    c = db.get(Claim, claim_id)
    if c is None:
        raise NotFoundError("Claim not found")
    check_employee(db, user, c.employee_id)
    return c


@router.get("/{claim_id}")
def get_claim(claim_id: int, db: DB, user: User = CanView):
    return claim_out(_get(db, user, claim_id))


@router.get("/{claim_id}/bill", response_class=FileResponse)
def bill(claim_id: int, db: DB, user: User = CanView):
    c = _get(db, user, claim_id)
    if not c.stored_filename:
        raise NotFoundError("No bill attached")
    path = documents.open_path(c)
    audit.log_event(db, "download", "pay_claims", c.id)
    db.commit()
    return FileResponse(path, media_type=c.content_type, filename=c.original_filename, headers={"Cache-Control": "no-store"})


@router.post("/{claim_id}/cancel")
def cancel(claim_id: int, db: DB, user: User = CanView):
    c = _get(db, user, claim_id)
    if c.employee_id != user.employee_id:
        raise PermissionDeniedError("You can only withdraw your own claims.")
    if c.status != RequestStatus.PENDING:
        raise AppError(f"This claim is already {c.status}.", code="bad_status")
    if c.approval_request_id:
        approvals.cancel(db, c.approval_request_id, user)
    c.status = RequestStatus.CANCELLED
    db.commit()
    return claim_out(c)
