"""
FastAPI application entry point.

Run locally:   uvicorn app.main:app --reload
App (UI):      http://localhost:8000
API docs:      http://localhost:8000/docs   (Swagger UI, served from our own files; off in production)
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import mimetypes
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, Response

from app.api.routes import approvals, auth, employees, privacy, users
from app.api.routes.recruitment import router as recruitment_router
from app.api.routes.onboarding import router as onboarding_router, settings_router as app_settings_router
from app.api.routes.payroll import routers as payroll_routers
from app.api.routes import analytics as analytics_routes, exits as exits_routes, relations as relations_routes, strategic as strategic_routes, workforce as workforce_routes
from app.api.routes.misc import (
    ai_router,
    client_router,
    audit_router,
    dashboard_router,
    docs_router,
    health_router,
    notif_router,
)
from app.core.config import settings
from app.core.errors import register_exception_handlers
from app.core.logging import setup_logging
from app.core.middleware import BodyLimitMiddleware, JsonGuardMiddleware, RequestContextMiddleware, SecurityHeadersMiddleware, frontend_version
from app.core.rate_limit import DefaultRateLimitMiddleware, limiter, rate_limit_handler

setup_logging()
logger = logging.getLogger("app")

TAGS = [
    {"name": "Auth", "description": "Sign in, tokens, password reset, preferences"},
    {"name": "Users & Roles", "description": "User accounts and the role/permission matrix"},
    {"name": "Employees", "description": "Employee master data and lookups"},
    {"name": "Approvals", "description": "Generic multi-step approval workflow engine"},
    {"name": "Recruitment", "description": "Jobs, candidates, screening, interviews, offers and vendors"},
    {"name": "Documents", "description": "Employee document upload/download"},
    {"name": "Notifications", "description": "In-app notifications"},
    {"name": "Audit", "description": "Who changed what, and when"},
    {"name": "Privacy (DPDP)", "description": "Consent, data export and erasure (DPDP Act 2023)"},
    {"name": "Dashboard", "description": "KPIs and chart data"},
    {"name": "Analytics", "description": "Dashboards, predictions, model versions and exports"},
    {"name": "AI", "description": "LLM text generation"},
    {"name": "Health", "description": "Liveness and readiness probes"},
]


def _contractor_alerts() -> None:
    from app.db.session import SessionLocal
    from app.services.exits import check_contractor_expiry

    with SessionLocal() as db:
        sent = check_contractor_expiry(db)
        db.commit()
        if sent:
            logger.info("Contractor document expiry alerts sent: %s", sent)


def _analytics_daily() -> None:
    """Retrain missing or old models, refresh attrition scores, send low-utilization alerts."""
    from app.db.session import SessionLocal
    from app.services.analytics import registry

    with SessionLocal() as db:
        registry.daily(db)


def _warm_up() -> None:
    """Reads the encrypted payslips once, so the first person to open Analytics after a start doesn't wait for it."""
    from app.db.session import SessionLocal
    from app.services.analytics import data

    with SessionLocal() as db:
        data.all_payslips(db)


async def _daily_jobs() -> None:
    """Once at start-up and then every 24 hours."""
    while True:
        for job in (_contractor_alerts, _warm_up, _analytics_daily):
            try:
                await run_in_threadpool(job)
            except Exception:  # a failed check must never stop the app
                logger.exception("Daily job failed: %s", job.__name__)
        await asyncio.sleep(24 * 3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.is_production:
        settings.validate_production()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    logger.info("Starting %s (%s)", settings.app_name, settings.environment)
    task = asyncio.create_task(_daily_jobs()) if settings.environment != "test" else None
    yield
    if task:
        task.cancel()
    logger.info("Shutting down")


def create_app() -> FastAPI:
    app = FastAPI(
        title=f"{settings.app_name} API",
        version="0.1.0",
        description="REST API for the HR Management System. Authorize with the `access_token` from `POST /auth/login`.",
        openapi_tags=TAGS,
        lifespan=lifespan,
        # FastAPI's own docs page loads scripts from another website and needs an inline
        # script, which our Content-Security-Policy forbids: see frontend/api-docs.
        docs_url=None,
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    # Middleware runs bottom-up: the last added is the outermost.
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, rate_limit_handler)
    app.add_middleware(JsonGuardMiddleware)
    # Normal requests are small JSON; upload routes raise this with max_body_size=UPLOAD_BODY.
    app.add_middleware(BodyLimitMiddleware, max_body_size=settings.max_json_bytes)
    app.add_middleware(DefaultRateLimitMiddleware)
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,  # needed for the refresh cookie
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Content-Disposition"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)

    register_exception_handlers(app)

    api = settings.api_prefix
    for router in (auth.router, users.router, employees.router, approvals.router, privacy.router, recruitment_router, onboarding_router, app_settings_router, *payroll_routers, workforce_routes.router, relations_routes.router, strategic_routes.router, exits_routes.router, exits_routes.settings_router, analytics_routes.router, analytics_routes.settings_router,
                   docs_router, notif_router, audit_router, dashboard_router, ai_router, client_router):
        app.include_router(router, prefix=api)
    # Health is available both at /health (for load balancers) and under the API prefix.
    app.include_router(health_router)
    app.include_router(health_router, prefix=api, include_in_schema=False)

    docs_page = settings.frontend_dir / "api-docs" / "index.html"
    if not settings.is_production and docs_page.is_file():
        @app.get("/docs", include_in_schema=False)
        def api_docs() -> FileResponse:
            return FileResponse(docs_page)

    # The plain HTML/CSS/JS frontend is served from "/" by FastAPI itself, so
    # one `uvicorn` command runs the whole app. Mounted last so API routes win.
    if settings.frontend_dir.is_dir():
        mimetypes.add_type("image/webp", ".webp")  # the background photos; not every Python/Windows set-up knows it
        app.add_api_route("/", app_page, methods=["GET", "HEAD"], include_in_schema=False)
        app.add_api_route("/index.html", app_page, methods=["GET", "HEAD"], include_in_schema=False)
        # The same files again at /v/<version>/..., the addresses app_page puts in the page.
        app.mount("/v/{version}", StaticFiles(directory=settings.frontend_dir), name="frontend-versioned")
        app.mount("/", StaticFiles(directory=settings.frontend_dir, html=True), name="frontend")
    else:
        logger.warning("Frontend folder not found at %s - serving the API only", settings.frontend_dir)
    return app


# The CSS and JS files in index.html: href="css/...", src="js/...", src="vendor/..."
_FILE_REF = re.compile(r'(\s(?:href|src)=")((?:css|js|vendor)/)')


def app_page(request: Request) -> Response:
    """index.html with the app version in the address of each CSS and JS file: js/app.js becomes v/<version>/js/app.js.

    After an update every address is new, so a browser can never mix old and new files. Browsers keep a file that came
    without a Cache-Control header for hours without asking the server again, and a page made of old and new modules
    does not start at all. The modules import each other by relative address, so all of them load from the same
    v/<version>/, and so do the photos that the CSS names."""
    page = (settings.frontend_dir / "index.html").read_text(encoding="utf-8")
    page = _FILE_REF.sub(rf"\g<1>v/{frontend_version()}/\g<2>", page)
    etag = f'"{hashlib.sha256(page.encode()).hexdigest()[:20]}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if etag in [t.strip().removeprefix("W/") for t in request.headers.get("if-none-match", "").split(",")]:
        return Response(status_code=304, headers=headers)
    return HTMLResponse(page, headers=headers)


app = create_app()
