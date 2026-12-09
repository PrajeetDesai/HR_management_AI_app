"""
Pipeline stage rules.

Applied -> Screened -> Interview -> Offer -> Joined, or Rejected at any point.

- Every move is a human action (an API call from a button, drag or key press)
  and is written to the stage history with who/when/note.
- "Joined" is only allowed once the candidate has an *accepted* offer.
- "Joined" is final. A rejected application can be reopened.
- Moving to Screened (or later) marks the candidate as shortlisted.
- Moving to Joined runs the `on_joined` hooks (Onboarding creates the joiner).
"""
from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ConflictError
from app.db.base import utcnow
from app.models.recruitment import Application, ApplicationStageHistory, Job, JobStatus, Offer, OfferStatus, Stage
from app.models.user import User

# Other modules react to a candidate joining (Onboarding creates the joiner record).
# Hooks run inside the same transaction as the stage move.
_JOINED_HOOKS: list[Callable[[Session, Application, User], None]] = []


def on_joined(fn: Callable[[Session, Application, User], None]):
    """Decorator: call fn(db, application, actor) whenever an application moves to Joined."""
    _JOINED_HOOKS.append(fn)
    return fn


STAGE_LABELS = {Stage.APPLIED: "Applied", Stage.SCREENED: "Screened", Stage.INTERVIEW: "Interview",
                Stage.OFFER: "Offer", Stage.JOINED: "Joined", Stage.REJECTED: "Rejected"}
ACTIVE_STAGES = {Stage.APPLIED, Stage.SCREENED, Stage.INTERVIEW, Stage.OFFER}


def has_accepted_offer(db: Session, application_id: int) -> bool:
    return db.scalar(select(Offer.id).where(Offer.application_id == application_id, Offer.status == OfferStatus.ACCEPTED)) is not None


def _record(db: Session, app: Application, from_stage: str | None, to_stage: str, actor: User | None, note: str | None) -> None:
    db.add(ApplicationStageHistory(application_id=app.id, from_stage=from_stage, to_stage=to_stage,
                                   changed_by_id=actor.id if actor else None, note=note))


def move(db: Session, app: Application, to_stage: str, actor: User, *, note: str | None = None, reason: str | None = None) -> Application:
    try:
        target = Stage(to_stage)
    except ValueError as exc:
        raise AppError(f"Unknown stage '{to_stage}'", code="invalid_stage") from exc
    current = Stage(app.stage)
    if target == current:
        raise AppError(f"Already in {STAGE_LABELS[target]}", code="same_stage")
    if current == Stage.JOINED:
        raise AppError("This candidate has joined - the pipeline is closed for this application.", code="stage_locked")
    if target == Stage.JOINED and not has_accepted_offer(db, app.id):
        raise AppError("Move to Joined only after the candidate has accepted an offer.", code="offer_not_accepted")
    if target == Stage.REJECTED and not (reason or note):
        reason = "Not specified"
    if target != Stage.REJECTED and app.job.status not in (JobStatus.OPEN, JobStatus.ON_HOLD) and target != Stage.JOINED:
        raise AppError("This job isn't open, so candidates can't move forward.", code="job_not_open")

    app.stage = target
    app.stage_changed_at = utcnow()
    if target in (Stage.SCREENED, Stage.INTERVIEW, Stage.OFFER, Stage.JOINED):
        app.shortlisted = True
    if target == Stage.REJECTED:
        app.rejection_reason = reason or note
    elif current == Stage.REJECTED:
        app.rejection_reason = None
    _record(db, app, current, target, actor, note or (f"Reason: {reason}" if reason else None))
    db.flush()
    if target == Stage.JOINED:
        for hook in _JOINED_HOOKS:
            hook(db, app, actor)
    return app


def add_to_job(db: Session, job: Job, candidate_id: int, actor: User, note: str | None = None) -> Application:
    if job.status != JobStatus.OPEN:
        raise AppError("Candidates can only be added to open jobs.", code="job_not_open")
    if db.scalar(select(Application.id).where(Application.job_id == job.id, Application.candidate_id == candidate_id)):
        raise ConflictError("This candidate is already in this job's pipeline.")
    app = Application(job_id=job.id, candidate_id=candidate_id, stage=Stage.APPLIED)
    db.add(app)
    db.flush()
    _record(db, app, None, Stage.APPLIED, actor, note or "Added to pipeline")
    db.flush()
    return app
