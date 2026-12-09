"""Audit log, notifications, documents, dashboard, AI and health endpoints."""
from __future__ import annotations

from collections import Counter
import logging
from datetime import date, datetime, time, timezone

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select, text

from app.api.deps import DB, UPLOAD_BODY, CurrentUser, require_permission
from app.core.config import settings
from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module
from app.core.rate_limit import limiter
from app.db.session import engine
from app.models.employee import Department, Employee, EmployeeStatus, Site
from app.models.misc import AuditLog, EmployeeDocument, Notification
from app.models.user import User
from app.schemas.common import Message, Page
from app.schemas.misc import (
    AuditLogOut,
    ClientError,
    DocumentOut,
    GenerateTextRequest,
    GenerateTextResponse,
    MarkRead,
    NotificationOut,
)
from app.services import audit, documents, llm, notifications
from app.services.access_scope import can_view_employee, scope_employee_query
from app.services.approval_engine import pending_for
from app.services.permissions import has_permission

# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------
audit_router = APIRouter(prefix="/audit", tags=["Audit"])


@audit_router.get("", response_model=Page[AuditLogOut])
def list_audit(
    db: DB,
    _: User = Depends(require_permission(Module.AUDIT, Action.VIEW)),
    entity_type: str | None = None,
    entity_id: str | None = None,
    user_id: int | None = None,
    action: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    stmt = select(AuditLog)
    for col, val in ((AuditLog.entity_type, entity_type), (AuditLog.entity_id, entity_id),
                     (AuditLog.user_id, user_id), (AuditLog.action, action)):
        if val is not None:
            stmt = stmt.where(col == val)
    if date_from:
        stmt = stmt.where(AuditLog.timestamp >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to:
        stmt = stmt.where(AuditLog.timestamp <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(AuditLog.timestamp.desc(), AuditLog.id.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return Page(items=rows, total=total, page=page, page_size=page_size)


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------
notif_router = APIRouter(prefix="/notifications", tags=["Notifications"])


@notif_router.get("", response_model=Page[NotificationOut])
def list_notifications(db: DB, user: CurrentUser, unread_only: bool = False,
                       page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    stmt = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Notification.created_at.desc(), Notification.id.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return Page(items=rows, total=total, page=page, page_size=page_size)


@notif_router.get("/unread-count")
def get_unread_count(db: DB, user: CurrentUser) -> dict[str, int]:
    return {"count": notifications.unread_count(db, user.id)}


@notif_router.post("/mark-read")
def mark_read(body: MarkRead, db: DB, user: CurrentUser) -> dict[str, int]:
    changed = notifications.mark_read(db, user.id, body.ids)
    db.commit()
    return {"updated": changed, "count": notifications.unread_count(db, user.id)}


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------
docs_router = APIRouter(tags=["Documents"])


def _check_documents_of(db, user: User, employee_id: int) -> None:
    """Documents show ID numbers and pay in clear, so somebody else's need the same permission as revealing those."""
    if db.get(Employee, employee_id) is None or not can_view_employee(db, user, employee_id):
        raise NotFoundError("Employee not found")
    if user.employee_id != employee_id and not has_permission(db, user.role, Module.EMPLOYEES, Action.VIEW_SENSITIVE):
        raise PermissionDeniedError("Other people's documents are visible to HR only.")


@docs_router.get("/employees/{employee_id}/documents", response_model=list[DocumentOut])
def list_documents(employee_id: int, db: DB, user: User = Depends(require_permission(Module.DOCUMENTS, Action.VIEW))):
    _check_documents_of(db, user, employee_id)
    return db.scalars(select(EmployeeDocument).where(EmployeeDocument.employee_id == employee_id)
                      .order_by(EmployeeDocument.created_at.desc())).all()


@docs_router.post("/employees/{employee_id}/documents", response_model=DocumentOut, status_code=201, max_body_size=UPLOAD_BODY)
def upload_document(
    employee_id: int, db: DB,
    file: UploadFile = File(...),
    category: str = Form("other", max_length=40),
    user: User = Depends(require_permission(Module.DOCUMENTS, Action.CREATE)),
):
    _check_documents_of(db, user, employee_id)
    doc = documents.save_upload(db, employee_id=employee_id, upload=file, category=category, uploaded_by_id=user.id)
    db.commit()
    return doc


@docs_router.get("/documents/categories")
def document_categories(_: CurrentUser) -> dict:
    return {"categories": sorted(documents.DOCUMENT_CATEGORIES), "allowed_extensions": sorted(settings.allowed_extensions),
            "max_size_mb": settings.max_upload_size_mb}


@docs_router.get("/documents/{document_id}/download", response_class=FileResponse)
def download_document(document_id: int, db: DB, user: User = Depends(require_permission(Module.DOCUMENTS, Action.VIEW))):
    doc = db.get(EmployeeDocument, document_id)
    if doc is None:
        raise NotFoundError("Document not found")
    _check_documents_of(db, user, doc.employee_id)
    path = documents.open_path(doc)
    audit.log_event(db, "download", "employee_documents", doc.id)
    db.commit()
    return FileResponse(path, media_type=doc.content_type, filename=doc.original_filename,
                        headers={"Cache-Control": "no-store"})


@docs_router.delete("/documents/{document_id}", response_model=Message)
def delete_document(document_id: int, db: DB, user: User = Depends(require_permission(Module.DOCUMENTS, Action.DELETE))):
    doc = db.get(EmployeeDocument, document_id)
    if doc is None:
        raise NotFoundError("Document not found")
    _check_documents_of(db, user, doc.employee_id)
    documents.delete_file(doc)
    db.delete(doc)
    db.commit()
    return Message(detail="Document deleted")


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
dashboard_router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@dashboard_router.get("/summary", summary="KPI numbers and chart series for the home dashboard")
def dashboard_summary(db: DB, user: User = Depends(require_permission(Module.EMPLOYEES, Action.VIEW))):
    def counted(*columns, join=None):
        stmt = select(*columns, func.count(Employee.id))
        return db.execute(scope_employee_query(db, user, stmt.outerjoin(join) if join else stmt).group_by(*columns)).all()

    today = date.today()
    status_counts = Counter({status: n for status, n in counted(Employee.status)})
    dept_counts = Counter({name or "Unassigned": n for name, n in counted(Department.name, join=Employee.department)})
    site_counts = Counter({name or "Unassigned": n for name, n in counted(Site.name, join=Employee.site)})

    # Joiners and exits for the last 12 months (oldest first).
    months: list[tuple[int, int]] = []
    y, m = today.year, today.month
    for _ in range(12):
        months.append((y, m))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    months.reverse()
    joins: Counter = Counter()
    exits: Counter = Counter()
    for counts, column in ((joins, Employee.joining_date), (exits, Employee.exit_date)):
        for d, n in counted(column):
            if d is not None:
                counts[(d.year, d.month)] += n

    pending = db.scalar(select(func.count()).select_from(pending_for(db, user).order_by(None).subquery())) or 0
    return {
        "kpis": {
            "headcount": status_counts.get(EmployeeStatus.ACTIVE, 0) + status_counts.get(EmployeeStatus.NOTICE, 0),
            "active": status_counts.get(EmployeeStatus.ACTIVE, 0),
            "on_notice": status_counts.get(EmployeeStatus.NOTICE, 0),
            "exited": status_counts.get(EmployeeStatus.EXITED, 0),
            "joined_this_month": joins.get((today.year, today.month), 0),
            "pending_approvals": pending,
        },
        "by_department": [{"label": k, "value": v} for k, v in dept_counts.most_common()],
        "by_site": [{"label": k, "value": v} for k, v in site_counts.most_common()],
        "by_status": [{"label": s.value, "value": status_counts.get(s, 0)} for s in EmployeeStatus],
        "trend": {
            "labels": [date(y, m, 1).strftime("%b %y") for y, m in months],
            "joined": [joins.get(k, 0) for k in months],
            "exited": [exits.get(k, 0) for k in months],
        },
    }


# ---------------------------------------------------------------------------
# AI
# ---------------------------------------------------------------------------
ai_router = APIRouter(prefix="/ai", tags=["AI"])


@ai_router.get("/status")
def ai_status(_: CurrentUser) -> dict:
    return {"provider": settings.llm_provider, "enabled": settings.llm_provider != "disabled"}


@ai_router.post("/generate", response_model=GenerateTextResponse)
def ai_generate(body: GenerateTextRequest, _: User = Depends(require_permission(Module.AI, Action.CREATE))):
    try:
        text_out = llm.generate_text(body.prompt, system=body.system, max_tokens=body.max_tokens)
    except llm.LLMDisabledError as exc:
        raise AppError(str(exc), code="ai_disabled", status_code=503) from exc
    except llm.LLMError as exc:
        raise AppError(str(exc), code="ai_error", status_code=502) from exc
    return GenerateTextResponse(provider=settings.llm_provider, text=text_out)


# ---------------------------------------------------------------------------
# Errors in the browser
# ---------------------------------------------------------------------------
client_router = APIRouter(tags=["System"])
client_log = logging.getLogger("hrms.browser")


@client_router.post("/client-errors", status_code=204, summary="A page reports an error, so it is in the server log with a request ID")
@limiter.limit("20/minute")
def client_error(request: Request, body: ClientError, _: CurrentUser) -> None:
    # %r keeps line breaks from starting a new log line
    client_log.warning("Browser error on %r: %r at %r %r", body.page, body.message, body.source, body.stack)


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------
health_router = APIRouter(tags=["Health"])


@health_router.get("/health", summary="Liveness: the process is up")
def health() -> dict:
    return {"status": "ok", "service": "hrms", "app": settings.app_name, "environment": settings.environment}


@health_router.get("/health/ready", summary="Readiness: dependencies (database, storage) are reachable")
def readiness() -> dict:
    checks: dict[str, str] = {}
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:  # noqa: BLE001
        checks["database"] = "error"
    try:
        settings.upload_dir.mkdir(parents=True, exist_ok=True)
        checks["storage"] = "ok"
    except OSError:
        checks["storage"] = "error"
    ok = all(v == "ok" for v in checks.values())
    if not ok:
        from fastapi.responses import JSONResponse

        return JSONResponse({"status": "degraded", "checks": checks}, status_code=503)
    return {"status": "ok", "checks": checks}
