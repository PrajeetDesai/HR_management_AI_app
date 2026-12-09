"""
Analytics API (module analytics).

view    dashboard, forecast, utilization and turnaround - managers get their reporting line
update  retrain models, thresholds and turnaround targets (Admin and HR)
export  Excel and PDF
Attrition risk is for the HR and Admin roles only, whatever the permission matrix says. Costs also need `employees` -> `view_sensitive`,
because they reveal salaries.
"""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import DB, require_permission
from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.core.permissions import Action, Module, Role
from app.models.analytics import AnalyticsModel
from app.models.employee import Department, Site
from app.models.user import User
from app.services import audit
from app.services.access_scope import visible_employee_ids
from app.services.analytics import data as D
from app.services.analytics import costs, export, forecast, overview, registry, turnaround, utilization
from app.services.analytics import settings as cfg
from app.schemas.common import SafeStr
from app.services.paging import PageNo, PageSize
from app.services.permissions import has_permission

M = Module.ANALYTICS
CanView = Depends(require_permission(M, Action.VIEW))
CanUpdate = Depends(require_permission(M, Action.UPDATE))
CanExport = Depends(require_permission(M, Action.EXPORT))
router = APIRouter(prefix="/analytics", tags=["Analytics"])
settings_router = APIRouter(prefix="/settings", tags=["Settings"])
NO_STORE = {"Cache-Control": "no-store"}
MAX_LISTED = 100  # people on the bench and alerts on the utilization screen (the exports have them all)


def access_for(db, user: User) -> overview.Access:
    return overview.Access(costs=has_permission(db, user.role, Module.EMPLOYEES, Action.VIEW_SENSITIVE), attrition=user.role in (Role.ADMIN, Role.HR))


def get_filters(db: DB, user: User = CanView, date_from: date | None = None, date_to: date | None = None, department_id: int | None = None,
                site_id: int | None = None) -> D.Filters:
    return D.make_filters(date_from, date_to, department_id, site_id, visible_employee_ids(db, user))


FilterDep = Annotated[D.Filters, Depends(get_filters)]


def need_attrition(db, user: User) -> None:
    if not access_for(db, user).attrition:
        raise PermissionDeniedError("Attrition risk is visible only to HR and Admin.")


def need_costs(db, user: User) -> None:
    if not access_for(db, user).costs:
        raise PermissionDeniedError("Cost analysis needs permission to view sensitive data.")


def people_page(rows: list[dict], search: str | None, sort: str | None, order: str, page: int, page_size: int) -> dict:
    """One page of calculated rows about people: every word typed must be in the name, code or department."""
    if search:
        wanted = search.lower().split()[:6]
        rows = [r for r in rows if all(any(w in str(r[k]).lower() for k in ("name", "code", "department")) for w in wanted)]
    if sort:  # rows without a value go last, whichever way round
        known = [r for r in rows if r[sort] is not None]
        known.sort(key=lambda r: r[sort].lower() if isinstance(r[sort], str) else r[sort], reverse=order == "desc")
        rows = known + [r for r in rows if r[sort] is None]
    start = (page - 1) * page_size
    return {"items": rows[start:start + page_size], "total": len(rows), "page": page, "page_size": page_size}


Search = Annotated[SafeStr | None, Query(max_length=80)]
Order = Literal["asc", "desc"]


def range_out(f: D.Filters) -> dict:
    return {"date_from": f.start, "date_to": f.end, "department_id": f.department_id, "site_id": f.site_id, "team_only": f.ids is not None}


# ---- Filters & KPIs ------------------------------------------------------------------------
@router.get("/meta", summary="Filter choices and what the user may see")
def meta(db: DB, user: User = CanView):
    a = access_for(db, user)
    return {"departments": [{"id": d.id, "name": d.name} for d in db.scalars(select(Department).order_by(Department.name))],
            "sites": [{"id": s.id, "name": s.name} for s in db.scalars(select(Site).order_by(Site.name))],
            "can": {"costs": a.costs, "attrition": a.attrition, "update": has_permission(db, user.role, M, Action.UPDATE), "export": has_permission(db, user.role, M, Action.EXPORT)},
            "today": date.today(), "team_only": visible_employee_ids(db, user) is not None}


@router.get("/kpis", summary="Key figures for the home dashboard (last 12 months)")
def home_kpis(db: DB, f: FilterDep, user: User = CanView):
    return overview.kpis(db, f, access_for(db, user), user)


@router.get("/overview", summary="Dashboard: KPIs and chart series")
def dashboard(db: DB, f: FilterDep, user: User = CanView):
    return {"range": range_out(f), **overview.dashboard(db, f, access_for(db, user), user)}


# ---- Attrition (5.1) - HR and Admin only ---------------------------------------------------------
@router.get("/attrition", summary="Attrition risk per employee (HR and Admin only)")
def attrition(db: DB, f: FilterDep, user: User = CanView):
    need_attrition(db, user)
    out = overview.attrition_view(db, f)
    out.pop("employees")
    return {"range": range_out(f), **out}


@router.get("/attrition/employees", summary="Risk per employee, highest first, a page at a time (HR and Admin only)")
def attrition_employees(db: DB, f: FilterDep, user: User = CanView, band: Literal["high", "medium", "low"] | None = None, search: Search = None,
                        sort: Literal["name", "score", "change"] | None = None, order: Order = "asc", page: PageNo = 1, page_size: PageSize = 10):
    need_attrition(db, user)
    rows = [r for r in overview.attrition_people(db, f) if band is None or r["band"] == band]
    return people_page(rows, search, sort, order, page, page_size)


@router.get("/attrition/{employee_id}", summary="All factors behind one employee's risk (HR and Admin only, audit-logged)")
def attrition_detail(employee_id: int, db: DB, user: User = CanView):
    need_attrition(db, user)
    emps = D.employees(db, D.Filters(date.today(), date.today(), ids=frozenset({employee_id})))
    s = next(iter(overview.scores(db, emps)), None)
    if s is None:
        raise NotFoundError("There is no score for this employee.")
    conf = cfg.get(db)["attrition"]
    model = db.get(AnalyticsModel, s.model_id)
    audit.log_event(db, "view_sensitive", "an_attrition_scores", employee_id)
    db.commit()
    return {**overview.score_row(s, emps.loc[employee_id], conf), "factors": s.factors, "scored_on": s.scored_on, "model_version": model.version if model else None,
            "horizon_months": (model.params or {}).get("horizon_months") if model else None, "base_rate": (model.metrics or {}).get("base_rate") if model else None}


# ---- Forecast (4.3) ----------------------------------------------------------------------------
@router.get("/forecast", summary="Headcount and hiring needs for the next 3-12 months")
def forecast_view(db: DB, f: FilterDep, user: User = CanView, months: int = Query(6, ge=3, le=12)):
    loaded = registry.load(db, "forecast") if f.ids is None else None
    out = forecast.compute(db, f, months, loaded[1] if loaded else None, int(cfg.get(db)["forecast"]["min_months"]))
    model = registry.model_out(loaded[0]) if loaded else None
    return {"range": range_out(f), **out, "model": {k: model[k] for k in ("version", "trained_at", "accuracy", "metric")} if model else None,
            "message": registry.not_enough(out["need"]) if out["status"] == "not_enough_data" else ""}


# ---- Utilization (4.6, 5.4) ------------------------------------------------------------------------
@router.get("/utilization", summary="Billable vs bench by month, department and project, with alerts")
def utilization_view(db: DB, f: FilterDep, user: User = CanView):
    out = utilization.compute(db, f)
    return {"range": range_out(f), **out, "bench": out["bench"][:MAX_LISTED], "bench_total": len(out["bench"]),
            "alerts": out["alerts"][:MAX_LISTED], "alert_count": len(out["alerts"])}


# ---- Costs (5.3, 5.5) ------------------------------------------------------------------------------
@router.get("/costs", summary="Cost per employee, department and project, month-on-month, with anomalies")
def costs_view(db: DB, f: FilterDep, user: User = CanView):
    need_costs(db, user)
    out = overview.costs_view(db, f, people=False)
    out.pop("employees")
    return {"range": range_out(f), **out}


@router.get("/costs/employees", summary="Cost per employee, highest first, a page at a time")
def costs_employees(db: DB, f: FilterDep, user: User = CanView, search: Search = None, order: Order = "asc", page: PageNo = 1, page_size: PageSize = 10,
                    sort: Literal["name", "project", "months", "total", "average", "latest", "change"] | None = None):
    need_costs(db, user)
    return people_page(costs.compute(db, f)["employees"], search, sort, order, page, page_size)


# ---- Turnaround (5.2) ------------------------------------------------------------------------------
@router.get("/turnaround", summary="Turnaround time of hiring, onboarding, approvals and grievances against targets")
def turnaround_view(db: DB, f: FilterDep, user: User = CanView):
    return {"range": range_out(f), **turnaround.compute(db, f, cfg.get(db)["targets"], user)}


# ---- Models --------------------------------------------------------------------------------------
@router.get("/models", summary="Model status and version history")
def models(db: DB, user: User = CanUpdate):
    rows = db.scalars(select(AnalyticsModel).order_by(AnalyticsModel.trained_at.desc(), AnalyticsModel.id.desc()).limit(100)).unique()
    return {"models": [registry.status(db, k, with_need=True) for k in registry.KINDS], "history": [registry.model_out(r) for r in rows], "retrain_days": cfg.get(db)["retrain_days"]}


class TrainIn(BaseModel):
    kind: Literal["all", "attrition", "forecast", "anomaly"] = "all"


@router.post("/models/train", summary="Retrain one model or all of them")
def train(body: TrainIn, db: DB, user: User = CanUpdate):
    results = registry.train_all(db, user) if body.kind == "all" else [registry.train(db, body.kind, user)]
    db.commit()
    return {"results": results}


# ---- Export --------------------------------------------------------------------------------------
def _report(db, user: User, f: D.Filters, section: str, months: int) -> tuple[dict, str]:
    access = access_for(db, user)
    allowed = export.allowed_sections(access)
    if section == "all":
        sections = allowed
    elif section not in export.SECTIONS:
        raise AppError("Unknown section.", code="unknown_section")
    elif section not in allowed:
        raise PermissionDeniedError("You don't have permission to export this section.")
    else:
        sections = [section]
    audit.log_event(db, "export", "analytics", section, details={"sections": sections, "from": f.start.isoformat(), "to": f.end.isoformat(),
                                                                 "department_id": f.department_id, "site_id": f.site_id})
    report = export.build(db, f, access, user, sections, steps=months)
    db.commit()
    return report, f"HR_analytics_{section}_{date.today().isoformat()}"


def _file(data: bytes, name: str, mime: str) -> Response:
    return Response(data, media_type=mime, headers={**NO_STORE, "Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/export.xlsx", response_class=Response, summary="Excel export of the filtered figures")
def export_xlsx(db: DB, f: FilterDep, user: User = CanExport, section: str = Query("all", max_length=20), months: int = Query(6, ge=3, le=12)):
    report, name = _report(db, user, f, section, months)
    return _file(export.to_xlsx(report), f"{name}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.get("/export.pdf", response_class=Response, summary="PDF export of the filtered figures")
def export_pdf(db: DB, f: FilterDep, user: User = CanExport, section: str = Query("all", max_length=20), months: int = Query(6, ge=3, le=12)):
    report, name = _report(db, user, f, section, months)
    return _file(export.to_pdf(report), f"{name}.pdf", "application/pdf")


# ---- Settings ------------------------------------------------------------------------------------
class SettingsIn(BaseModel):
    retrain_days: int | None = None
    attrition: dict[str, float] | None = None
    forecast: dict[str, float] | None = None
    anomaly: dict[str, float] | None = None
    utilization: dict[str, float] | None = None
    targets: dict[str, float] | None = None


def settings_out(db) -> dict:
    return {"settings": cfg.get(db), "processes": cfg.PROCESSES, "limits": {f"{s}.{n}": v for (s, n), v in cfg.LIMITS.items()}}


@settings_router.get("/analytics", summary="Thresholds and turnaround targets")
def get_settings(db: DB, _: User = CanView):
    return settings_out(db)


@settings_router.put("/analytics")
def put_settings(body: SettingsIn, db: DB, user: User = CanUpdate):
    cfg.put(db, body.model_dump(exclude_none=True), user.id)
    db.commit()
    return settings_out(db)
