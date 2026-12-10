"""
Notification service: in-app notifications + email over SMTP.

In-app notifications are rows in `notifications` (the frontend polls the
unread count). Emails are queued on the DB session and only sent *after the
transaction commits*, in a background thread - so a rolled-back request never
emails anyone, and slow SMTP never blocks an API response.
"""
from __future__ import annotations

import logging
import re
import smtplib
import ssl
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr
from html import escape

from sqlalchemy import event, func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.base import utcnow
from app.models.misc import Notification
from app.models.user import User

logger = logging.getLogger(__name__)
_email_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="smtp")
_PENDING_KEY = "pending_emails"


@dataclass(frozen=True)
class Attachment:
    filename: str
    data: bytes
    mime: str = "application/octet-stream"  # e.g. "application/pdf", "text/calendar; method=REQUEST"


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    text: str
    html: str | None = None
    attachments: tuple[Attachment, ...] = ()
    cc: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------
def mask_email(address: str) -> str:
    """For logs: 'asha.rao@example.com' -> 'as***@example.com'."""
    name, _, domain = address.partition("@")
    return f"{name[:2]}***@{domain}" if domain else "***"


def one_line(text: str, limit: int = 200) -> str:
    """Line breaks in a subject or address would let someone add their own email headers."""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", text or "").strip()[:limit]


def send_email_now(email: Email) -> None:
    """Synchronous SMTP send. Logs (never raises) on failure. Subjects and addresses stay out of the log."""
    if not settings.smtp_enabled:
        logger.info("SMTP disabled - email not sent", extra={"to": mask_email(email.to)})
        return
    try:
        _send(_build(email))
        logger.info("Email sent", extra={"to": mask_email(email.to)})
    except Exception:  # noqa: BLE001 - email failure must not break the app
        logger.exception("Email send failed", extra={"to": mask_email(email.to)})


def _build(email: Email) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((settings.smtp_from_name, settings.smtp_from_email))
    msg["To"] = one_line(email.to, 320)
    msg["Subject"] = one_line(email.subject)
    if email.cc:
        msg["Cc"] = ", ".join(one_line(c, 320) for c in email.cc)
    msg.set_content(email.text)
    if email.html:
        msg.add_alternative(email.html, subtype="html")
    for att in email.attachments:
        main, _, rest = att.mime.partition("/")
        subtype, _, params = rest.partition(";")
        extra = dict(p.strip().split("=", 1) for p in params.split(";") if "=" in p)
        msg.add_attachment(att.data, maintype=main, subtype=subtype.strip(), filename=one_line(att.filename), params=extra)
    return msg


def _send(msg: EmailMessage) -> None:
    if settings.smtp_port == 465:
        server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=ssl.create_default_context(), timeout=20)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
        if settings.smtp_use_tls:
            server.starttls(context=ssl.create_default_context())
    with server:
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(msg)


def queue_email(db: Session, email: Email) -> None:
    """Send this email after the current transaction commits."""
    db.info.setdefault(_PENDING_KEY, []).append(email)


@event.listens_for(Session, "after_commit")
def _dispatch_after_commit(session: Session) -> None:
    for email in session.info.pop(_PENDING_KEY, []):
        try:
            _email_pool.submit(send_email_now, email)
        except RuntimeError:  # the app is shutting down; the data itself is already saved
            logger.warning("Email not sent: the app is shutting down", extra={"to": mask_email(email.to)})


@event.listens_for(Session, "after_rollback")
def _discard_after_rollback(session: Session) -> None:
    session.info.pop(_PENDING_KEY, None)


def app_url(link: str | None = None) -> str:
    """Absolute URL for an in-app route. The frontend uses hash routes,
    so "/approvals/12" becomes "http://host/#/approvals/12"."""
    base = settings.frontend_url.rstrip("/")
    return f"{base}/#{link}" if link else f"{base}/"


def render_email_html(title: str, body: str, link: str | None) -> str:
    """Minimal, inline-styled HTML email. All dynamic text is escaped."""
    button = ""
    if link:
        url = escape(app_url(link))
        button = (f'<p><a href="{url}" style="background:#1d4ed8;color:#fff;padding:10px 18px;'
                  f'border-radius:8px;text-decoration:none;display:inline-block">Open {escape(settings.app_name)}</a></p>')
    return (f'<div style="font-family:Segoe UI,Arial,sans-serif;max-width:560px;margin:auto;color:#0f2a21">'
            f'<h2 style="color:#1d4ed8">{escape(title)}</h2><p>{escape(body)}</p>{button}'
            f'<p style="color:#4b6157;font-size:12px">{escape(settings.app_name)}</p></div>')


# ---------------------------------------------------------------------------
# In-app
# ---------------------------------------------------------------------------
def notify(
    db: Session,
    user_ids: list[int] | set[int],
    title: str,
    body: str = "",
    *,
    link: str | None = None,
    category: str = "info",
    email: bool = True,
) -> list[Notification]:
    """Create in-app notifications (and optionally emails) for users. Caller commits."""
    ids = set(user_ids)
    if not ids:
        return []
    title = one_line(title)
    created = []
    users = db.scalars(select(User).where(User.id.in_(ids), User.is_active.is_(True))).all()
    for user in users:
        n = Notification(user_id=user.id, title=title, body=body, link=link, category=category)
        db.add(n)
        created.append(n)
        if email:
            queue_email(db, Email(to=user.email, subject=title, text=f"{body}\n\n{app_url(link)}",
                                  html=render_email_html(title, body, link)))
    db.flush()
    return created


def notify_role(db: Session, role: str, title: str, body: str = "", **kwargs) -> list[Notification]:
    ids = set(db.scalars(select(User.id).where(User.role == role, User.is_active.is_(True))))
    return notify(db, ids, title, body, **kwargs)


def unread_count(db: Session, user_id: int) -> int:
    return db.scalar(
        select(func.count()).select_from(Notification).where(Notification.user_id == user_id, Notification.is_read.is_(False))
    ) or 0


def mark_read(db: Session, user_id: int, ids: list[int] | None = None) -> int:
    """Mark given (or all) notifications read for the user. Returns rows changed."""
    stmt = update(Notification).where(Notification.user_id == user_id, Notification.is_read.is_(False))
    if ids:
        stmt = stmt.where(Notification.id.in_(ids))
    result = db.execute(stmt.values(is_read=True, read_at=utcnow()))
    return result.rowcount or 0
