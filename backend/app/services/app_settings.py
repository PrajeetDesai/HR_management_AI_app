"""Runtime settings stored in the `app_settings` table (changed from Settings, no restart needed)."""
from __future__ import annotations

import copy

from sqlalchemy.orm import Session

from app.models.misc import AppSetting

DEFAULTS: dict[str, dict] = {
    # Employee code: prefix + year + sequence, e.g. EMP-2026-0001 (sequence restarts each year).
    "employee_code_format": {"prefix": "EMP", "separator": "-", "year": "YYYY", "digits": 4},
    # Exit policy (Settings -> Exit policy).
    "exit_policy": {
        "notice_days": 60, "probation_months": 6, "probation_notice_days": 15, "notice_by_designation": {}, "notice_month_days": 30,
        # Payment of Gratuity: last drawn wages x 15/26 x years of service (5 years minimum, part-year above 6 months rounds up).
        # min_wage_percent: treat wages as at least this % of gross (0 = use only the chosen components).
        "gratuity": {"enabled": True, "min_years": 5, "days_per_year": 15, "month_days": 26, "round_up_after_months": 6, "cap": 2_000_000,
                     "wage_components": ["basic"], "min_wage_percent": 0},
        "encashment": {"enabled": True, "leave_codes": ["EL"], "max_days": 45, "month_days": 30, "wage_components": ["basic"], "recover_negative": True},
    },
    "analytics": {},  # thresholds and targets: defaults in services/analytics/settings.py
}


def get(db: Session, key: str) -> dict:
    row = db.get(AppSetting, key)
    value = copy.deepcopy(DEFAULTS.get(key, {}))
    if row is not None:
        value.update(row.value or {})
    return value


def put(db: Session, key: str, value: dict, *, user_id: int | None = None) -> dict:
    row = db.get(AppSetting, key)
    if row is None:
        row = AppSetting(key=key, value=value, updated_by_id=user_id)
        db.add(row)
    else:
        row.value = dict(value)
        row.updated_by_id = user_id
    db.flush()
    return get(db, key)
