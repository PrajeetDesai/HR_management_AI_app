"""Recruitment API - every route requires a `recruitment` module permission."""
from fastapi import APIRouter

import app.services.recruitment  # noqa: F401  (registers approval hooks)
from app.api.routes.recruitment import applications, candidates, interviews, jobs, offers, vendors
from app.api.routes.recruitment.common import CanView
from app.core.config import settings
from app.models.user import User
from app.services.recruitment import calendars

router = APIRouter(prefix="/recruitment", tags=["Recruitment"])
for sub in (jobs.router, candidates.router, applications.router, interviews.router, offers.router, vendors.router):
    router.include_router(sub)


@router.get("/integrations", summary="Which optional integrations are configured")
def integrations(_: User = CanView):

    return {"email": settings.smtp_enabled, "llm": settings.llm_provider, "calendars": calendars.status()}
