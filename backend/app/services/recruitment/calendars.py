"""
Optional external calendar availability (free/busy) for interview panels.

Nothing here is required: the HRMS clash check always works on its own.
These checks run only when credentials are present in .env:

Google Workspace (service account with domain-wide delegation, scope
calendar.freebusy):  GOOGLE_SERVICE_ACCOUNT_FILE, GOOGLE_CALENDAR_SUBJECT
Microsoft 365 (app registration, application permission Calendars.Read):
                     MS_TENANT_ID, MS_CLIENT_ID, MS_CLIENT_SECRET, MS_ORGANIZER_EMAIL

Any error (network, permissions, bad config) is logged and reported as a
warning - it never blocks scheduling. Calls use plain HTTPS (httpx); the
Google service-account JWT is signed with PyJWT (RS256).
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone

import httpx
import jwt

from app.core.config import settings

logger = logging.getLogger(__name__)
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_FREEBUSY_URL = "https://www.googleapis.com/calendar/v3/freeBusy"
GRAPH_SCHEDULE_URL = "https://graph.microsoft.com/v1.0/users/{user}/calendar/getSchedule"


def google_configured() -> bool:
    return bool(settings.google_service_account_file and settings.google_calendar_subject)


def microsoft_configured() -> bool:
    return bool(settings.ms_tenant_id and settings.ms_client_id and settings.ms_client_secret and settings.ms_organizer_email)


def status() -> dict:
    return {"google": google_configured(), "microsoft": microsoft_configured()}


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def google_busy(emails: list[str], start: datetime, end: datetime, client: httpx.Client) -> dict[str, list[tuple[datetime, datetime]]]:
    with open(settings.google_service_account_file, encoding="utf-8") as f:
        sa = json.load(f)
    now = int(time.time())
    assertion = jwt.encode({
        "iss": sa["client_email"], "sub": settings.google_calendar_subject,
        "scope": "https://www.googleapis.com/auth/calendar.freebusy",
        "aud": sa.get("token_uri", GOOGLE_TOKEN_URL), "iat": now, "exp": now + 3600,
    }, sa["private_key"], algorithm="RS256")
    tok = client.post(sa.get("token_uri", GOOGLE_TOKEN_URL),
                      data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
    tok.raise_for_status()
    res = client.post(GOOGLE_FREEBUSY_URL, headers={"Authorization": f"Bearer {tok.json()['access_token']}"},
                      json={"timeMin": _iso(start), "timeMax": _iso(end), "items": [{"id": e} for e in emails]})
    res.raise_for_status()
    out = {}
    for email, cal in res.json().get("calendars", {}).items():
        out[email] = [(_parse(b["start"]), _parse(b["end"])) for b in cal.get("busy", [])]
    return out


def microsoft_busy(emails: list[str], start: datetime, end: datetime, client: httpx.Client) -> dict[str, list[tuple[datetime, datetime]]]:
    tok = client.post(f"https://login.microsoftonline.com/{settings.ms_tenant_id}/oauth2/v2.0/token", data={
        "client_id": settings.ms_client_id, "client_secret": settings.ms_client_secret,
        "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"})
    tok.raise_for_status()
    fmt = "%Y-%m-%dT%H:%M:%S"
    res = client.post(GRAPH_SCHEDULE_URL.format(user=settings.ms_organizer_email),
                      headers={"Authorization": f"Bearer {tok.json()['access_token']}"},
                      json={"schedules": emails,
                            "startTime": {"dateTime": start.astimezone(timezone.utc).strftime(fmt), "timeZone": "UTC"},
                            "endTime": {"dateTime": end.astimezone(timezone.utc).strftime(fmt), "timeZone": "UTC"},
                            "availabilityViewInterval": 30})
    res.raise_for_status()
    out = {}
    for sched in res.json().get("value", []):
        items = [i for i in sched.get("scheduleItems", []) if i.get("status") in ("busy", "oof", "tentative")]
        out[sched["scheduleId"]] = [(_parse(i["start"]["dateTime"]), _parse(i["end"]["dateTime"])) for i in items]
    return out


def external_busy(emails: list[str], start: datetime, end: datetime, client: httpx.Client | None = None) -> dict:
    """{"checked": [providers], "busy": {email: [(s, e)]}, "warnings": [...]}"""
    result = {"checked": [], "busy": {}, "warnings": []}
    if not emails or not (google_configured() or microsoft_configured()):
        return result
    own = client is None
    client = client or httpx.Client(timeout=10)
    try:
        for name, configured, fn in (("google", google_configured, google_busy), ("microsoft", microsoft_configured, microsoft_busy)):
            if not configured():
                continue
            try:
                for email, spans in fn(emails, start, end, client).items():
                    result["busy"].setdefault(email, []).extend(spans)
                result["checked"].append(name)
            except Exception as exc:  # noqa: BLE001 - external calendars must never break scheduling
                logger.warning("Calendar availability check failed", extra={"provider": name, "error": str(exc)})
                result["warnings"].append(f"Couldn't check {name.title()} calendars right now.")
    finally:
        if own:
            client.close()
    return result


def clashes_from_busy(busy: dict, start: datetime, end: datetime) -> list[dict]:
    out = []
    for email, spans in busy.items():
        for s, e in spans:
            if s < end and e > start:
                out.append({"email": email, "starts_at": s.isoformat(), "ends_at": e.isoformat()})
    return out
