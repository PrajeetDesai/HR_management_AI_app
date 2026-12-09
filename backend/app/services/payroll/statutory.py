"""
Statutory rules: PF (7.1), ESIC (7.2), Professional Tax (7.3) and payroll/claims policy.

Every rate, threshold and slab comes from `pay_statutory_settings` (Settings -> Statutory),
versioned by effective date: the row with the latest `effective_from` on or before the
payroll month applies. `DEFAULTS` is only the *seed* for a new installation.
"""
from __future__ import annotations

import math
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.payroll import StatutorySetting

KINDS = ("pf", "esic", "pt", "payroll", "claims")

DEFAULTS: dict[str, dict] = {
    "pf": {"employee_rate": 12.0, "employer_rate": 12.0, "eps_rate": 8.33, "edli_rate": 0.5, "admin_rate": 0.5,
           "wage_ceiling": 15000, "restrict_to_ceiling": True, "wage_components": ["basic"]},
    "esic": {"employee_rate": 0.75, "employer_rate": 3.25, "wage_threshold": 21000},
    "pt": {"default_state": "Gujarat", "states": {
        "Gujarat": {"slabs": [{"above": 0, "amount": 0}, {"above": 12000, "amount": 200}]},
        "Maharashtra": {"slabs": [{"above": 0, "amount": 0}, {"above": 7500, "amount": 175},
                                  {"above": 10000, "amount": 200, "february_amount": 300}]},
        "Karnataka": {"slabs": [{"above": 0, "amount": 0}, {"above": 24999, "amount": 200}]},
    }},
    "payroll": {"ot_multiplier": 2.0, "ot_month_hours": 208, "ot_components": ["basic"], "min_ot_minutes": 60,
                "fallback_split": {"basic": 40, "hra": 20, "special_allowance": 35, "other_allowances": 5}},
    "claims": {"max_bill_age_days": 90,
               "reimbursement_limits": {"medical": 1250, "internet": 1000, "fuel": 3000, "meals": 2000, "other": 1000},
               "travel": {"da_per_day": {"A": 1500, "B": 1000, "C": 750}, "lodging_per_night": {"A": 4000, "B": 2500, "C": 1500},
                          "km_rate": {"own_car": 12, "own_bike": 5}, "same_day_da_percent": 50,
                          "fare_caps": {"bus": None, "train": None, "taxi": 3000, "air": 15000}}},
}
DEFAULT_EFFECTIVE_FROM = date(2024, 4, 1)


def rupees(value: float) -> int:
    """Round half up to whole rupees (PF, PT and salary components)."""
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def rupees_up(value: float) -> int:
    """ESIC rounds contributions up to the next rupee."""
    return int(math.ceil(round(value, 6)))


def seed_defaults(db: Session) -> None:
    for kind, config in DEFAULTS.items():
        if not db.scalar(select(StatutorySetting.id).where(StatutorySetting.kind == kind)):
            db.add(StatutorySetting(kind=kind, effective_from=DEFAULT_EFFECTIVE_FROM, config=config, note="Default rates"))
    db.flush()


def get(db: Session, kind: str, on: date) -> dict:
    row = db.scalar(select(StatutorySetting).where(StatutorySetting.kind == kind, StatutorySetting.effective_from <= on)
                    .order_by(StatutorySetting.effective_from.desc()))
    if row is None:
        raise AppError(f"No {kind.upper()} settings are effective on {on.isoformat()}. Add them in Statutory settings.",
                       code="statutory_missing")
    return row.config


def validate(kind: str, config: dict) -> dict:
    """Light validation so a typo can't break payroll."""
    def num(d, key, lo=0, hi=None):
        v = d.get(key)
        if not isinstance(v, (int, float)) or v < lo or (hi is not None and v > hi):
            raise AppError(f"{key} must be a number{f' between {lo} and {hi}' if hi is not None else f' >= {lo}'}", code="invalid_setting")

    if kind == "pf":
        for k in ("employee_rate", "employer_rate", "eps_rate", "edli_rate", "admin_rate"):
            num(config, k, 0, 100)
        num(config, "wage_ceiling", 0)
        if config["eps_rate"] > config["employer_rate"]:
            raise AppError("EPS rate can't exceed the employer rate", code="invalid_setting")
    elif kind == "esic":
        for k in ("employee_rate", "employer_rate"):
            num(config, k, 0, 100)
        num(config, "wage_threshold", 0)
    elif kind == "pt":
        states = config.get("states") or {}
        if config.get("default_state") not in states:
            raise AppError("The default state must have slabs", code="invalid_setting")
        for state, spec in states.items():
            slabs = spec.get("slabs") or []
            if not slabs:
                raise AppError(f"{state}: add at least one slab", code="invalid_setting")
            for s in slabs:
                num(s, "above", 0)
                num(s, "amount", 0, 2500)  # Constitution art. 276: PT max 2,500 a year
    elif kind == "payroll":
        num(config, "ot_multiplier", 1, 5)
        num(config, "ot_month_hours", 1)
    elif kind == "claims":
        if not isinstance(config.get("reimbursement_limits"), dict) or not isinstance(config.get("travel"), dict):
            raise AppError("reimbursement_limits and travel are required", code="invalid_setting")
    else:
        raise AppError("Unknown setting kind", code="invalid_setting")
    return config


# ---------------------------------------------------------------------------
# PF (EPF + EPS + EDLI)
# ---------------------------------------------------------------------------
def pf(pf_wages: float, cfg: dict, *, applicable: bool = True) -> dict:
    zero = {"pf_wages": 0, "epf_wages": 0, "eps_wages": 0, "edli_wages": 0, "employee": 0, "eps": 0, "epf_diff": 0,
            "edli": 0, "admin": 0}
    if not applicable or pf_wages <= 0:
        return zero
    ceiling = cfg["wage_ceiling"]
    capped = min(pf_wages, ceiling)
    epf_wages = capped if cfg.get("restrict_to_ceiling", True) else pf_wages
    employee = rupees(epf_wages * cfg["employee_rate"] / 100)
    eps = rupees(capped * cfg["eps_rate"] / 100)  # EPS is always on wages up to the ceiling
    employer_total = rupees(epf_wages * cfg["employer_rate"] / 100)
    return {"pf_wages": rupees(pf_wages), "epf_wages": rupees(epf_wages), "eps_wages": rupees(capped), "edli_wages": rupees(capped),
            "employee": employee, "eps": eps, "epf_diff": max(0, employer_total - eps),
            "edli": rupees(capped * cfg["edli_rate"] / 100), "admin": rupees(epf_wages * cfg["admin_rate"] / 100)}


# ---------------------------------------------------------------------------
# ESIC
# ---------------------------------------------------------------------------
def esic_eligible(fixed_monthly_gross: float, cfg: dict) -> bool:
    """Coverage is decided on the full-month (fixed) gross, not on a month cut short by LOP."""
    return 0 < fixed_monthly_gross <= cfg["wage_threshold"]


def esic(esic_wages: float, cfg: dict, *, eligible: bool) -> dict:
    if not eligible or esic_wages <= 0:
        return {"esic_wages": 0, "employee": 0, "employer": 0}
    return {"esic_wages": rupees(esic_wages), "employee": rupees_up(esic_wages * cfg["employee_rate"] / 100),
            "employer": rupees_up(esic_wages * cfg["employer_rate"] / 100)}


# ---------------------------------------------------------------------------
# Professional Tax
# ---------------------------------------------------------------------------
def pt_state(cfg: dict, preferred: str | None) -> str:
    states = cfg["states"]
    if preferred:
        for name in states:
            if name.lower() == preferred.strip().lower():
                return name
    return cfg["default_state"]


def professional_tax(gross: float, cfg: dict, state: str, month: int) -> int:
    slabs = sorted(cfg["states"][state]["slabs"], key=lambda s: s["above"])
    amount = 0
    for slab in slabs:
        if gross > slab["above"] or (slab["above"] == 0 and gross >= 0):
            amount = slab.get("february_amount", slab["amount"]) if month == 2 else slab["amount"]
    return int(amount) if gross > 0 else 0
