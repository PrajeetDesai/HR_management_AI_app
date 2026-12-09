"""
Reimbursements (3.6) and travel claims - TA/DA (3.9).

Reimbursement: the bill is read with the Phase 3 OCR helper (PDF text, Word, or Tesseract
for images when installed) to find the amount and date; the monthly limit for the
category (Statutory settings -> claims) is checked. Approval: `reimbursement` workflow.

Travel: TA = own-vehicle km x rate, or the fare capped per mode; DA = per-day rate by
city tier (same-day trips get a percentage); lodging capped per night by tier.
Approval: `travel_claim` workflow. Approved claims are paid in the next payroll run.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.employee import Employee
from app.models.payroll import Claim, RequestStatus
from app.models.user import User
from app.services import approval_engine as approvals
from app.services import documents
from app.services.onboarding import verification
from app.services.payroll import statutory

CATEGORIES = ("medical", "internet", "fuel", "meals", "other")
MODES = ("bus", "train", "air", "taxi", "own_car", "own_bike")
TIERS = ("A", "B", "C")
OPEN = (RequestStatus.PENDING, RequestStatus.APPROVED, RequestStatus.PAID)
BILL_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "docx", "txt"}

_AMOUNT_LINE = re.compile(r"(grand\s*total|net\s*(amount|payable)|total\s*(amount)?|amount\s*(paid|payable|due)?|₹|rs\.?|inr)", re.I)
_NUMBER = re.compile(r"(?<![\d.])(\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d+\.\d{2}|\d{2,7})(?![\d.])")


def read_amount(text: str) -> float | None:
    """Largest number on a 'total/amount/₹' line; else the largest number with paise."""
    def nums(s):
        out = []
        for m in _NUMBER.findall(s):
            try:
                out.append(float(m.replace(",", "")))
            except ValueError:
                pass
        return out

    candidates = [n for line in text.splitlines() if _AMOUNT_LINE.search(line) for n in nums(line)]
    candidates = [n for n in candidates if 0 < n < 10_000_000 and not (1900 <= n <= 2100 and n == int(n))]
    if not candidates:
        candidates = [float(m.replace(",", "")) for m in re.findall(r"\d+(?:,\d{3})*\.\d{2}", text)]
    return max(candidates) if candidates else None


def read_bill(filename: str, data: bytes) -> dict:
    ex = verification.extract_text(filename, data)
    dates = [d for d in verification.find_dates(ex.text) if d <= date.today()] if ex.text else []
    return {"method": ex.method, "amount": read_amount(ex.text) if ex.text else None,
            "date": max(dates).isoformat() if dates else None, "note": ex.note}


def _month_bounds(d: date) -> tuple[date, date]:
    start = d.replace(day=1)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt - timedelta(days=1)


def reimbursement_check(db: Session, employee_id: int, category: str, bill_date: date, amount: float, cfg: dict,
                        ocr: dict | None = None, exclude_id: int | None = None) -> dict:
    if category not in cfg["reimbursement_limits"]:
        raise AppError(f"No policy limit is set for '{category}'.", code="bad_category")
    if bill_date > date.today():
        raise AppError("The bill date is in the future.", code="bad_date")
    notes, flags = [], []
    age_limit = cfg.get("max_bill_age_days", 90)
    if (date.today() - bill_date).days > age_limit:
        flags.append("old_bill")
        notes.append(f"Bill is older than {age_limit} days")
    limit = float(cfg["reimbursement_limits"][category])
    start, end = _month_bounds(bill_date)
    used = db.scalar(select(func.coalesce(func.sum(func.coalesce(Claim.amount_approved, Claim.amount_eligible)), 0)).where(
        Claim.employee_id == employee_id, Claim.kind == "reimbursement", Claim.category == category, Claim.status.in_(OPEN),
        Claim.bill_date >= start, Claim.bill_date <= end, Claim.id != (exclude_id or -1))) or 0
    remaining = max(0.0, limit - float(used))
    eligible = round(min(amount, remaining), 2)
    if amount > remaining:
        flags.append("over_limit")
        notes.append(f"Monthly {category} limit is ₹{limit:,.0f}; ₹{float(used):,.0f} already claimed this month, so ₹{eligible:,.0f} is eligible")
    if ocr:
        if ocr.get("amount") is not None and abs(ocr["amount"] - amount) > 1:
            flags.append("amount_mismatch")
            notes.append(f"The bill shows ₹{ocr['amount']:,.2f}; claimed ₹{amount:,.2f}")
        if ocr.get("date") and ocr["date"] != bill_date.isoformat():
            flags.append("date_mismatch")
            notes.append(f"The bill is dated {ocr['date']}; claimed date {bill_date.isoformat()}")
        if ocr.get("method") == "none":
            notes.append(ocr.get("note") or "Bill not read automatically - check it by eye")
    return {"limit": limit, "used_this_month": float(used), "eligible": eligible, "flags": flags, "notes": notes}


def travel_calc(t: dict, cfg: dict) -> dict:
    """TA/DA for one trip. t = {from_date, to_date, city_tier, mode, distance_km, fare, lodging}."""
    tc = cfg["travel"]
    start, end = t["from_date"], t["to_date"]
    if end < start:
        raise AppError("The trip ends before it starts.", code="bad_dates")
    if end > date.today():
        raise AppError("Claim a trip after it ends.", code="bad_dates")
    tier, mode = t["city_tier"], t["mode"]
    if tier not in tc["da_per_day"]:
        raise AppError("Unknown city tier", code="bad_tier")
    days = (end - start).days + 1
    nights = days - 1
    notes = []
    if mode in tc.get("km_rate", {}):
        km = float(t.get("distance_km") or 0)
        if km <= 0:
            raise AppError("Enter the distance travelled.", code="bad_distance")
        ta = round(km * tc["km_rate"][mode], 2)
        ta_claimed = ta
        notes.append(f"Own vehicle: {km:g} km x ₹{tc['km_rate'][mode]}/km")
    else:
        ta_claimed = float(t.get("fare") or 0)
        cap = (tc.get("fare_caps") or {}).get(mode)
        ta = round(min(ta_claimed, cap), 2) if cap is not None else ta_claimed
        if cap is not None and ta_claimed > cap:
            notes.append(f"{mode.title()} fare capped at ₹{cap:,.0f}")
    rate = float(tc["da_per_day"][tier])
    if days == 1:
        da = round(rate * tc.get("same_day_da_percent", 50) / 100, 2)
        notes.append(f"Same-day trip: {tc.get('same_day_da_percent', 50)}% DA")
    else:
        da = rate * days
    lodging_claimed = float(t.get("lodging") or 0)
    lodging_cap = float(tc["lodging_per_night"][tier]) * nights
    lodging = round(min(lodging_claimed, lodging_cap), 2)
    if lodging_claimed > lodging_cap:
        notes.append(f"Lodging capped at ₹{tc['lodging_per_night'][tier]:,.0f} x {nights} night(s)")
    claimed = round(ta_claimed + da + lodging_claimed, 2)
    eligible = round(ta + da + lodging, 2)
    return {"days": days, "nights": nights, "ta": ta, "da": da, "da_rate": rate, "lodging": lodging, "claimed": claimed,
            "eligible": eligible, "notes": notes, "flags": ["capped"] if eligible < claimed else []}


def _submit(db: Session, claim: Claim, user: User, emp: Employee, workflow: str, title: str) -> None:
    ar = approvals.submit(db, workflow, requester=user, entity_type="claim", entity_id=claim.id, title=title,
                          payload={"employee": emp.full_name, "category": claim.category, "claimed": f"INR {claim.amount_claimed:,.2f}",
                                   "eligible": f"INR {claim.amount_eligible:,.2f}", "notes": "; ".join(claim.calculation.get("notes", [])) or "-"})
    claim.approval_request_id = ar.id
    if ar.status == "approved":
        claim.status, claim.amount_approved = RequestStatus.APPROVED, claim.amount_eligible


def create_reimbursement(db: Session, user: User, data: dict, upload=None) -> Claim:
    emp = _employee(db, user)
    cfg = statutory.get(db, "claims", data["bill_date"])
    stored, ocr = None, {}
    if upload is not None:
        stored = documents.store_stream(upload.file, upload.filename or "bill", allowed=BILL_EXTENSIONS)
        ocr = read_bill(stored.original_filename, documents.read_bytes(stored.stored_filename))
    try:
        check = reimbursement_check(db, emp.id, data["category"], data["bill_date"], data["amount"], cfg, ocr)
    except AppError:
        if stored:
            documents.delete_file(stored)
        raise
    claim = Claim(employee_id=emp.id, kind="reimbursement", category=data["category"], description=data.get("description") or "",
                  bill_date=data["bill_date"], amount_claimed=data["amount"], amount_eligible=check["eligible"], calculation=check,
                  ocr=ocr, status=RequestStatus.PENDING, requested_by_id=user.id,
                  stored_filename=stored.stored_filename if stored else None, original_filename=stored.original_filename if stored else None,
                  content_type=stored.content_type if stored else None)
    db.add(claim)
    db.flush()
    _submit(db, claim, user, emp, "reimbursement", f"Reimbursement: {emp.full_name} - {data['category']} ₹{data['amount']:,.0f}")
    db.flush()
    return claim


def create_travel(db: Session, user: User, data: dict, upload=None) -> Claim:
    emp = _employee(db, user)
    cfg = statutory.get(db, "claims", data["to_date"])
    calc = travel_calc(data, cfg)
    stored = documents.store_stream(upload.file, upload.filename or "tickets", allowed=BILL_EXTENSIONS) if upload is not None else None
    travel = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in data.items() if k != "description"}
    claim = Claim(employee_id=emp.id, kind="travel", category="travel", description=data.get("description") or "",
                  bill_date=data["to_date"], amount_claimed=calc["claimed"], amount_eligible=calc["eligible"], calculation=calc,
                  travel=travel, status=RequestStatus.PENDING, requested_by_id=user.id,
                  stored_filename=stored.stored_filename if stored else None, original_filename=stored.original_filename if stored else None,
                  content_type=stored.content_type if stored else None)
    db.add(claim)
    db.flush()
    _submit(db, claim, user, emp, "travel_claim", f"Travel claim: {emp.full_name} - {data.get('destination') or 'trip'} ₹{calc['eligible']:,.0f}")
    db.flush()
    return claim


def _employee(db: Session, user: User) -> Employee:
    if user.employee_id is None:
        raise AppError("Your login isn't linked to an employee record.", code="no_employee")
    return db.get(Employee, user.employee_id)


def _decided(db: Session, request) -> None:
    claim = db.get(Claim, int(request.entity_id))
    if claim is None or claim.approval_request_id != request.id or claim.status != RequestStatus.PENDING:
        return
    if request.status == "approved":
        claim.status, claim.amount_approved = RequestStatus.APPROVED, claim.amount_eligible
    elif request.status == "rejected":
        claim.status = RequestStatus.REJECTED
    else:
        claim.status = RequestStatus.CANCELLED
    db.flush()


approvals.on_decision("reimbursement", "claim")(_decided)
approvals.on_decision("travel_claim", "claim")(_decided)
