"""Onboarding API - every route requires an `onboarding` module permission."""
from fastapi import APIRouter

import app.services.onboarding  # noqa: F401  (registers the recruitment on_joined hook)
from app.api.routes.onboarding import checklists, documents, induction, joiners, records

router = APIRouter(tags=["Onboarding"])
# Fixed paths (/induction/..., /ocr-status, /employee-code/...) before /{onboarding_id}.
for sub in (induction.router, records.router, documents.router, checklists.router, joiners.router):
    router.include_router(sub)

settings_router = records.settings_router
