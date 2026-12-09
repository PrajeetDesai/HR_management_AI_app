"""Analytics settings (Settings -> Analytics), stored in the app setting "analytics"."""
from __future__ import annotations

import copy

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services import app_settings

KEY = "analytics"
PROCESSES = {"hiring": "Time to hire", "requisition": "Requisition to joining", "onboarding": "Onboarding", "approvals": "Approvals",
             "grievances": "Grievances"}
DEFAULTS: dict = {
    "retrain_days": 30,  # models older than this are retrained when the app starts
    "attrition": {"min_rows": 300, "min_exits": 15, "horizon_months": 6, "medium_percent": 15, "high_percent": 30},
    "forecast": {"min_months": 18},
    "anomaly": {"min_rows": 150, "min_months": 6, "flag_percent": 3},
    "utilization": {"low_percent": 70, "bench_days": 30, "drop_points": 10},
    "targets": {"hiring": 45, "requisition": 60, "onboarding": 15, "approvals": 3, "grievances": 10},  # calendar days
}
# (section, field): (minimum, maximum)
LIMITS = {
    ("attrition", "min_rows"): (50, 1_000_000), ("attrition", "min_exits"): (5, 10_000), ("attrition", "horizon_months"): (3, 12),
    ("attrition", "medium_percent"): (1, 99), ("attrition", "high_percent"): (2, 100),
    ("forecast", "min_months"): (12, 60),
    ("anomaly", "min_rows"): (50, 1_000_000), ("anomaly", "min_months"): (3, 36), ("anomaly", "flag_percent"): (0.5, 20),
    ("utilization", "low_percent"): (1, 100), ("utilization", "bench_days"): (1, 365), ("utilization", "drop_points"): (1, 100),
    **{("targets", k): (0.5, 365) for k in PROCESSES},
}
WHOLE = {"min_rows", "min_exits", "horizon_months", "min_months", "bench_days"}


def get(db: Session) -> dict:
    saved = app_settings.get(db, KEY)
    out = copy.deepcopy(DEFAULTS)
    for k, v in saved.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k].update({f: x for f, x in v.items() if f in out[k]})
        elif k in out:
            out[k] = v
    return out


def _number(value, lo: float, hi: float, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
        raise AppError(f"{label} must be a number between {lo:g} and {hi:g}.", code="invalid_setting")


def put(db: Session, values: dict, user_id: int | None) -> dict:
    """Validate and save. Unknown fields are ignored; missing ones keep their current value."""
    merged = get(db)
    for k, v in values.items():
        if k in merged and isinstance(merged[k], dict):
            merged[k].update({f: x for f, x in (v or {}).items() if f in merged[k]})
        elif k in merged:
            merged[k] = v
    _number(merged["retrain_days"], 1, 365, "Retrain after (days)")
    for (section, name), (lo, hi) in LIMITS.items():
        value = merged[section][name]
        _number(value, lo, hi, f"{section.title()}: {name.replace('_', ' ')}")
        if name in WHOLE and value != int(value):
            raise AppError(f"{section.title()}: {name.replace('_', ' ')} must be a whole number.", code="invalid_setting")
        merged[section][name] = int(value) if value == int(value) else float(value)
    if merged["attrition"]["medium_percent"] >= merged["attrition"]["high_percent"]:
        raise AppError("The high risk threshold must be above the medium one.", code="invalid_setting")
    app_settings.put(db, KEY, merged, user_id=user_id)
    return merged


def band(score: float, cfg: dict) -> str:
    """low | medium | high for an attrition probability (0-1)."""
    pct = score * 100
    return "high" if pct >= cfg["high_percent"] else "medium" if pct >= cfg["medium_percent"] else "low"
