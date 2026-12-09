"""
Model versions: train, save (joblib in storage/models), load, and retrain when old.

Files are checked against the SHA-256 in the database before they are loaded, because loading a joblib file runs code: a changed or
swapped file is refused. Models are rebuilt from the database at any time, so they need no backup.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from datetime import date, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ConflictError
from app.db.base import utcnow
from app.models.analytics import AnalyticsModel, AttritionScore
from app.models.user import User
from app.services.analytics import anomalies, attrition, forecast, utilization
from app.services.analytics import settings as cfg

logger = logging.getLogger(__name__)
KINDS = {
    "attrition": {"label": "Attrition risk", "method": "XGBoost", "module": attrition,
                  "description": "Who may resign in the coming months, and why. Uses tenure, pay, raises, ratings, attendance, promotions and engagement."},
    "forecast": {"label": "Headcount and hiring forecast", "method": "Holt-Winters", "module": forecast,
                 "description": "Headcount, exits and hires for the next 3 to 12 months, for the company, each department and each site."},
    "anomaly": {"label": "Payroll cost anomalies", "method": "Isolation Forest", "module": anomalies,
                "description": "Unusual payslips and department costs in reviewed and locked payroll runs."},
}
KEEP_FILES = 5
_FILE_RE = re.compile(r"^[a-z]+_v\d+\.joblib$")
_lock = threading.Lock()
_cache: dict[str, tuple[int, str, dict]] = {}  # kind -> (model id, sha256, payload)


def check_kind(kind: str) -> None:
    if kind not in KINDS:
        raise AppError("Unknown model.", code="unknown_model")


def latest(db: Session, kind: str) -> AnalyticsModel | None:
    return db.scalar(select(AnalyticsModel).where(AnalyticsModel.kind == kind, AnalyticsModel.status == "active").order_by(AnalyticsModel.version.desc()))


def requirements(db: Session, kind: str) -> dict:
    return KINDS[kind]["module"].requirements(db, cfg.get(db)[kind])


def _sha256(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(db: Session, kind: str) -> tuple[AnalyticsModel, dict] | None:
    """(row, payload) of the newest version; None when there is none or its file is missing, changed or unreadable."""
    row = latest(db, kind)
    if row is None or not row.filename or not _FILE_RE.match(row.filename):
        return None
    cached = _cache.get(kind)
    if cached and cached[:2] == (row.id, row.sha256):
        return row, cached[2]
    path = settings.model_dir / row.filename
    try:
        if _sha256(path) != row.sha256:
            logger.error("Model file checksum mismatch - not loaded", extra={"file": row.filename})
            return None
        import joblib

        payload = joblib.load(path)
    except Exception as exc:  # noqa: BLE001 - missing file, or saved by another library version
        logger.warning("Model file can't be loaded - retrain the model", extra={"file": row.filename, "error": str(exc)})
        return None
    _cache[kind] = (row.id, row.sha256, payload)
    return row, payload


def _save(kind: str, version: int, payload: dict) -> tuple[str, str, int]:
    import joblib

    settings.model_dir.mkdir(parents=True, exist_ok=True)
    name = f"{kind}_v{version}.joblib"
    tmp = settings.model_dir / f".{name}.{os.getpid()}.tmp"
    joblib.dump(payload, tmp, compress=3)
    os.replace(tmp, settings.model_dir / name)
    path = settings.model_dir / name
    return name, _sha256(path), path.stat().st_size


def _remove_old_files(db: Session, kind: str) -> None:
    rows = db.scalars(select(AnalyticsModel).where(AnalyticsModel.kind == kind, AnalyticsModel.filename.is_not(None)).order_by(AnalyticsModel.version.desc())).all()
    for row in rows[KEEP_FILES:]:
        if _FILE_RE.match(row.filename or ""):
            (settings.model_dir / row.filename).unlink(missing_ok=True)
        row.filename = None


def train(db: Session, kind: str, user: User | None = None, *, trigger: str = "manual", today: date | None = None) -> dict:
    """Train one model and commit. Returns {kind, ok, message, ...}; raises only when a training is already running.
    When anything fails, the earlier version and its scores stay in use."""
    check_kind(kind)
    if not _lock.acquire(blocking=False):
        raise ConflictError("A training is already running. Try again in a moment.", code="training_running")
    try:
        meta, config = KINDS[kind], cfg.get(db)[kind]
        need = meta["module"].requirements(db, config, today)
        if not need["ok"]:
            return {"kind": kind, "label": meta["label"], "ok": False, "code": "not_enough_data", "need": need["need"], "message": not_enough(need["need"])}
        started = time.perf_counter()
        try:
            result = meta["module"].train(db, config, today)
            version = (db.scalar(select(func.max(AnalyticsModel.version)).where(AnalyticsModel.kind == kind)) or 0) + 1
            filename, sha, size = _save(kind, version, result["payload"])
            db.execute(update(AnalyticsModel).where(AnalyticsModel.kind == kind).values(status="archived"))
            row = AnalyticsModel(kind=kind, version=version, trigger=trigger, trained_by_id=user.id if user else None, rows_used=result["rows_used"],
                                 accuracy=result["accuracy"], metric=result["metric"], metrics=result["metrics"], params=result["params"],
                                 features=result["features"], data_from=result["data_from"], data_to=result["data_to"], filename=filename, sha256=sha,
                                 size_bytes=size, seconds=round(time.perf_counter() - started, 1))
            db.add(row)
            db.flush()
            if kind == "attrition":
                attrition.score(db, result["payload"], row.id, today)
            _remove_old_files(db, kind)
            db.commit()
        except Exception as exc:  # noqa: BLE001 - reported to the user
            db.rollback()
            logger.exception("Training failed", extra={"model": kind})
            return {"kind": kind, "label": meta["label"], "ok": False, "code": "failed",
                    "message": f"Training failed ({type(exc).__name__}). The earlier version stays in use."}
        _cache[kind] = (row.id, sha, result["payload"])
        logger.info("Model trained", extra={"model": kind, "version": version, "rows": row.rows_used, "accuracy": row.accuracy})
        return {"kind": kind, "label": meta["label"], "ok": True, "version": version, "rows_used": row.rows_used, "accuracy": row.accuracy, "metric": row.metric,
                "message": f"Version {version} trained on {row.rows_used:,} rows."}
    finally:
        _lock.release()


def not_enough(need: list[dict]) -> str:
    missing = [f"{n['have']:,} of {n['need']:,} {n['label']}" for n in need if n["have"] < n["need"]]
    return "Not enough data: " + "; ".join(missing) + "."


def train_all(db: Session, user: User | None = None, *, trigger: str = "manual", today: date | None = None) -> list[dict]:
    return [train(db, kind, user, trigger=trigger, today=today) for kind in KINDS]


def is_stale(row: AnalyticsModel | None, days: float) -> bool:
    return row is None or utcnow() - row.trained_at > timedelta(days=days)


def retrain_stale(db: Session) -> list[dict]:
    """App start (and every 24 hours): train models that are missing, unreadable or older than the setting."""
    days = cfg.get(db)["retrain_days"]
    out = []
    for kind in KINDS:
        if is_stale(latest(db, kind), days) or load(db, kind) is None:
            out.append(train(db, kind, trigger="auto"))
    return out


def daily(db: Session) -> None:
    """Retrain old models, refresh attrition scores and send low-utilization alerts. Each step is independent."""
    for step in (retrain_stale, refresh_scores, utilization.send_alerts):
        try:
            step(db)
            db.commit()
        except Exception:  # noqa: BLE001 - one failed step must not stop the others
            db.rollback()
            logger.exception("Analytics daily step failed: %s", step.__name__)


def refresh_scores(db: Session, today: date | None = None) -> int:
    """Score again with today's data when the scores are from an earlier day."""
    today = today or date.today()
    loaded = load(db, "attrition")
    if loaded is None:
        return 0
    newest = db.scalar(select(func.max(AttritionScore.scored_on)))
    if newest == today:
        return 0
    return attrition.score(db, loaded[1], loaded[0].id, today)


def model_out(row: AnalyticsModel) -> dict:
    return {"id": row.id, "kind": row.kind, "version": row.version, "status": row.status, "trigger": row.trigger, "trained_at": row.trained_at,
            "trained_by": row.trained_by.full_name if row.trained_by else None, "data_from": row.data_from, "data_to": row.data_to, "rows_used": row.rows_used,
            "accuracy": row.accuracy, "metric": row.metric, "metrics": row.metrics, "params": row.params, "features": row.features,
            "size_bytes": row.size_bytes, "seconds": row.seconds, "has_file": bool(row.filename)}


def status(db: Session, kind: str, *, with_need: bool = False) -> dict:
    """ready | not_trained | not_enough_data. The data requirements are counted when the model isn't ready, or on request."""
    meta, row = KINDS[kind], latest(db, kind)
    usable = row is not None and load(db, kind) is not None
    need = requirements(db, kind) if with_need or not usable else {"ok": True, "need": []}
    state = "ready" if usable else "not_trained" if need["ok"] else "not_enough_data"
    return {"kind": kind, "label": meta["label"], "method": meta["method"], "description": meta["description"], "state": state, "need": need["need"],
            "enough_data": need["ok"], "message": "" if need["ok"] else not_enough(need["need"]), "model": model_out(row) if usable else None,
            "age_days": (utcnow() - row.trained_at).days if usable else None, "stale": usable and is_stale(row, cfg.get(db)["retrain_days"])}
