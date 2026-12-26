"""A therapist's own Google Calendar. Off until the Google keys and GOOGLE_CALENDAR=1 are set.

Saarthi asks Google for as little as it can: to manage a calendar it creates itself ("Saarthi"), and to see when the person
is busy. It cannot read what any event is, and cannot touch their other calendars. Sessions appear as "Saarthi session"
without a name, because calendars are often shared with family or colleagues.

The worker goes round every five minutes. Busy times hide open slots from clients and are checked again when one books, so
something added in Google in the last few minutes can still be booked over."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlencode

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from backend.app.auth import get_optional_current_user, require_roles
from backend.app.bookings import CANCELLED
from backend.app.config import settings
from backend.app.db import SessionLocal, get_db
from backend.app.models import (
    AuditLog,
    AvailabilitySlot,
    Booking,
    CalendarBusy,
    CalendarLink,
    GroupMeeting,
    TherapistProfile,
    User,
    UserRole,
)
from backend.app.notifications import notify_user
from backend.app.ratelimit import account_rate_limit
from backend.app.schemas import BaseModel
from backend.app.signin import GOOGLE_AUTH, GOOGLE_TOKEN, google_available, public_base

log = logging.getLogger(__name__)
router = APIRouter(tags=["calendar"])
therapist_only = require_roles(UserRole.therapist)
API = "https://www.googleapis.com/calendar/v3"
REVOKE = "https://oauth2.googleapis.com/revoke"
SCOPES = ("https://www.googleapis.com/auth/calendar.app.created", "https://www.googleapis.com/auth/calendar.freebusy")
COOKIE = "calendar_flow"
AHEAD_DAYS, CHUNK_DAYS = 84, 28  # weekly hours reach twelve weeks ahead
EVERY = timedelta(minutes=5)
MOST_CHANGES = 100  # in one round; the rest follow in the next


class Disconnected(Exception):
    """Google no longer accepts the permission: it was withdrawn, or it expired."""


class CalendarOut(BaseModel):
    available: bool
    connected: bool = False
    broken: bool = False
    synced_at: datetime | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _on(request: Request) -> bool:
    return os.getenv("GOOGLE_CALENDAR", "0") == "1" and google_available(request)


def _callback() -> str:
    return f"{public_base()}/api/calendar/google/callback"


def _token(**data: str) -> dict[str, Any]:
    reply = httpx.request("POST", GOOGLE_TOKEN, timeout=10, data={"client_id": os.getenv("GOOGLE_CLIENT_ID", ""), "client_secret": os.getenv("GOOGLE_CLIENT_SECRET", ""), **data})
    if reply.status_code == 400 and reply.json().get("error") == "invalid_grant":
        raise Disconnected
    reply.raise_for_status()
    return reply.json()


# ---------- connecting ----------

@router.get("/therapists/me/calendar", response_model=CalendarOut)
def my_calendar(request: Request, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> CalendarOut:
    row = db.scalar(select(CalendarLink).where(CalendarLink.user_id == user.id))
    return CalendarOut(available=_on(request), connected=row is not None, broken=bool(row and row.broken), synced_at=row.synced_at if row else None)


@router.get("/therapists/me/calendar/google", dependencies=[Depends(account_rate_limit)])
def connect_calendar(request: Request, user: User = Depends(therapist_only)) -> Response:
    if not _on(request):
        raise HTTPException(status_code=404, detail="Google Calendar is not available")
    flow = {"state": secrets.token_urlsafe(24), "verifier": secrets.token_urlsafe(48), "user": user.id}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(str(flow["verifier"]).encode()).digest()).rstrip(b"=").decode()
    response = RedirectResponse(f"{GOOGLE_AUTH}?" + urlencode({
        "client_id": os.getenv("GOOGLE_CLIENT_ID"), "redirect_uri": _callback(), "response_type": "code", "scope": " ".join(SCOPES), "state": flow["state"],
        "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent"}), status_code=303)
    sealed = jwt.encode(flow | {"exp": _now() + timedelta(minutes=10)}, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    response.set_cookie(COOKIE, sealed, httponly=True, samesite="lax", secure=public_base().startswith("https"), max_age=600, path="/")
    return response


@router.get("/calendar/google/callback", dependencies=[Depends(account_rate_limit)])
def calendar_callback(request: Request, state: str = "", code: str = "", db: Session = Depends(get_db), user: User | None = Depends(get_optional_current_user)) -> Response:
    def back(result: str, then: BackgroundTask | None = None) -> RedirectResponse:
        response = RedirectResponse(f"/therapist/availability?calendar={result}", status_code=303, background=then)
        response.delete_cookie(COOKIE, path="/")
        return response

    try:
        flow = jwt.decode(request.cookies.get(COOKIE, ""), settings.jwt_secret, algorithms=[settings.jwt_algorithm], options={"require": ["exp", "state"]})
        if not code or user is None or user.role != UserRole.therapist or user.id != flow["user"] or not hmac.compare_digest(str(flow["state"]), state):
            return back("failed")
        reply = _token(code=code, code_verifier=str(flow["verifier"]), redirect_uri=_callback(), grant_type="authorization_code")
        refresh = str(reply["refresh_token"])
    except (jwt.PyJWTError, httpx.HTTPError, Disconnected, KeyError, ValueError):
        return back("failed")
    if not set(SCOPES) <= set(str(reply.get("scope", "")).split()):  # Google lets people untick each one
        return back("partial")
    row = db.scalar(select(CalendarLink).where(CalendarLink.user_id == user.id))
    if row is None:
        row = CalendarLink(user_id=user.id, refresh_token=refresh, pushed={})
        db.add(row)
    else:  # perhaps another Google account: start from nothing
        row.refresh_token, row.calendar_id, row.pushed, row.broken, row.tried_at = refresh, None, {}, False, None
    db.add(AuditLog(action="calendar.connect", actor_id=user.id, entity_type="user", entity_id=user.id, details={}))
    db.commit()
    return back("connected", BackgroundTask(sync_one, user.id))


@router.delete("/therapists/me/calendar", response_model=CalendarOut)
def disconnect_calendar(request: Request, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> CalendarOut:
    """Forget the permission here and at Google. The "Saarthi" calendar stays in their account: it is theirs to delete."""
    row = db.scalar(select(CalendarLink).where(CalendarLink.user_id == user.id))
    if row is not None:
        token = row.refresh_token
        db.delete(row)
        db.execute(delete(CalendarBusy).where(CalendarBusy.user_id == user.id))
        db.add(AuditLog(action="calendar.disconnect", actor_id=user.id, entity_type="user", entity_id=user.id, details={}))
        db.commit()
        try:
            httpx.request("POST", REVOKE, data={"token": token}, timeout=10)
        except httpx.HTTPError:
            log.warning("google did not confirm that a calendar permission was withdrawn")
    return CalendarOut(available=_on(request))


# ---------- the worker ----------

def _wanted(db: Session, user_id: int) -> dict[str, tuple[datetime, datetime]]:
    """Everything that should be in the calendar from now on. The keys follow Google's rule for event ids: a to v and digits."""
    now = _now()
    sessions = db.execute(select(Booking.id, AvailabilitySlot.starts_at, AvailabilitySlot.ends_at).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id)
                          .join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id)
                          .where(TherapistProfile.user_id == user_id, Booking.status != CANCELLED, AvailabilitySlot.ends_at > now).order_by(AvailabilitySlot.starts_at))
    groups = db.execute(select(GroupMeeting.id, GroupMeeting.starts_at, GroupMeeting.ends_at).where(GroupMeeting.therapist_user_id == user_id, GroupMeeting.cancelled_at.is_(None),
                                                                                                  GroupMeeting.ends_at > now))
    return {f"saarthis{i}": (a, b) for i, a, b in sessions} | {f"saarthig{i}": (a, b) for i, a, b in groups}


def _mark(times: tuple[datetime, datetime]) -> list[str]:
    return [t.astimezone(timezone.utc).isoformat() for t in times]


class _Google:
    def __init__(self, access: str) -> None:
        self.headers = {"Authorization": f"Bearer {access}"}

    def __call__(self, method: str, path: str, body: dict[str, Any] | None = None, allow: tuple[int, ...] = ()) -> httpx.Response:
        reply = httpx.request(method, f"{API}{path}", headers=self.headers, json=body, timeout=10)
        if reply.status_code == 401:
            raise Disconnected
        if reply.status_code not in allow:
            reply.raise_for_status()
        return reply


def _push(google: _Google, calendar: str, wanted: dict[str, tuple[datetime, datetime]], pushed: dict[str, list[str]]) -> bool:
    """Bring the calendar in line, writing down each step in `pushed`. False: the calendar itself is gone."""
    events = f"/calendars/{quote(calendar, safe='')}/events"
    now, left = _now().isoformat(), MOST_CHANGES
    for key in [k for k in pushed if k not in wanted]:
        if pushed[key][1] > now:  # cancelled; one that simply is over stays as history
            if not left:
                return True
            left -= 1
            google("DELETE", f"{events}/{key}", allow=(404, 410))
        del pushed[key]
    for key, times in wanted.items():
        mark = _mark(times)
        if pushed.get(key) == mark:
            continue
        if not left:
            return True
        left -= 1
        body = {"summary": "Saarthi session", "start": {"dateTime": mark[0]}, "end": {"dateTime": mark[1]}, "status": "confirmed", "visibility": "private"}
        if google("PUT", f"{events}/{key}", body, allow=(404,)).status_code == 404 and google("POST", events, body | {"id": key}, allow=(404,)).status_code == 404:
            return False
        pushed[key] = mark
    return True


def _busy(google: _Google) -> list[tuple[datetime, datetime]]:
    start, out = _now(), []
    for day in range(0, AHEAD_DAYS, CHUNK_DAYS):
        a = start + timedelta(days=day)
        answer = google("POST", "/freeBusy", {"timeMin": a.isoformat(), "timeMax": (a + timedelta(days=CHUNK_DAYS)).isoformat(), "items": [{"id": "primary"}]}).json()["calendars"]["primary"]
        if answer.get("errors"):
            raise ValueError("google could not read the main calendar")
        out += [(datetime.fromisoformat(b["start"]), datetime.fromisoformat(b["end"])) for b in answer.get("busy", [])]
    return out


def sync_one(user_id: int) -> bool:
    """No database connection or lock is held while Google answers."""
    with SessionLocal() as db:
        row = db.scalar(select(CalendarLink).where(CalendarLink.user_id == user_id, CalendarLink.broken.is_(False)).with_for_update(skip_locked=True))
        if row is None:
            return False
        row.tried_at = _now()
        db.commit()
        token, calendar, pushed, wanted = row.refresh_token, row.calendar_id, dict(row.pushed), _wanted(db, user_id)
    broken, busy = False, None
    try:
        google = _Google(_token(refresh_token=token, grant_type="refresh_token")["access_token"])
        for _ in range(2):  # the second time only if the person deleted the calendar
            if calendar is None:
                calendar, pushed = google("POST", "/calendars", {"summary": "Saarthi", "timeZone": "Asia/Kolkata"}).json()["id"], {}
            if _push(google, calendar, wanted, pushed):
                break
            calendar = None
        busy = _busy(google)
    except Disconnected:
        broken = True
    except (httpx.HTTPError, KeyError, ValueError) as exc:  # try again in five minutes; keep what is known
        log.warning("calendar of user %s was not updated: %s", user_id, type(exc).__name__)
    with SessionLocal() as db:
        row = db.scalar(select(CalendarLink).where(CalendarLink.user_id == user_id).with_for_update())
        if row is None or row.refresh_token != token:  # disconnected or connected anew meanwhile
            return False
        row.calendar_id, row.pushed = calendar, pushed
        if broken or busy is not None:
            db.execute(delete(CalendarBusy).where(CalendarBusy.user_id == user_id))
        if busy is not None:
            row.synced_at = _now()
            db.add_all(CalendarBusy(user_id=user_id, starts_at=a, ends_at=b) for a, b in busy)
        if broken:
            row.broken = True
            notify_user(db, user_id, "calendar_broken", "/therapist/availability")
        db.commit()
    return busy is not None


def sync_due() -> int:
    if os.getenv("GOOGLE_CALENDAR", "0") != "1":
        return 0
    with SessionLocal() as db:
        due = db.scalars(select(CalendarLink.user_id).where(CalendarLink.broken.is_(False), or_(CalendarLink.tried_at.is_(None), CalendarLink.tried_at < _now() - EVERY + timedelta(seconds=30)))
                         .order_by(CalendarLink.tried_at.asc().nulls_first())).all()
    return sum(sync_one(user_id) for user_id in due)
