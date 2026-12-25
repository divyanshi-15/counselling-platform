"""Video sessions (docs/adr/0008). The two browsers talk to each other directly (WebRTC, encrypted end to end between them);
this module only introduces them. It carries connection offers over a WebSocket, keeps the client in a waiting room until the
therapist admits them, and records who joined and when. No audio or video passes through it.

Several API processes may serve one call, so presence and messages go through Redis."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit
from uuid import uuid4

import anyio
import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.auth import COOKIE, TWO_STEP_FIRST, _user_for_token, needs_two_step, require_roles
from backend.app.bookings import booking_for_participant
from backend.app.consents import consent_text, has_consent
from backend.app.db import ANON_CONTEXT, SessionLocal, get_db, system_privileges
from backend.app.models import AvailabilitySlot, Booking, CallSession, GroupMeeting, SessionRecording, TherapistProfile, User, UserRole
from backend.app.redis_client import get_redis, redis_url
from backend.app.security import is_our_origin

log = logging.getLogger(__name__)
router = APIRouter(tags=["calls"])
Role = Literal["client", "therapist"]

PRESENCE_TTL = 30  # seconds without a ping before someone counts as gone
ROOM_TTL = 6 * 3600
MAX_MESSAGE = 64 * 1024
MAX_MESSAGES_PER_MINUTE = 600
RECHECK_SECONDS = 60


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _window(slot: AvailabilitySlot | GroupMeeting) -> tuple[datetime, datetime]:
    return (slot.starts_at - timedelta(minutes=float(os.getenv("CALL_OPENS_MINUTES_BEFORE", "15"))),
            slot.ends_at + timedelta(minutes=float(os.getenv("CALL_CLOSES_MINUTES_AFTER", "60"))))


class IceServer(BaseModel):
    urls: list[str]
    username: str | None = None
    credential: str | None = None


class CallOut(BaseModel):
    booking_id: int
    client_id: int
    starts_at: datetime
    ends_at: datetime
    opens_at: datetime
    closes_at: datetime
    is_open: bool
    other_name: str
    needs_consent: bool
    consent_title: str
    consent_text: str
    note_taker: str | None = None
    note_taker_title: str
    note_taker_text: str
    ice_servers: list[IceServer]


def ice_servers(user_id: int) -> list[IceServer]:
    """STUN and TURN addresses. TURN logins are made per person and expire (coturn's shared-secret scheme)."""
    servers = [IceServer(urls=[u]) for u in filter(None, (u.strip() for u in os.getenv("STUN_URLS", "").split(",")))]
    urls, secret = [u.strip() for u in os.getenv("TURN_URLS", "").split(",") if u.strip()], os.getenv("TURN_SECRET", "")
    if urls and secret:
        name = f"{int(time.time()) + 4 * 3600}:{user_id}"
        digest = hmac.new(secret.encode(), name.encode(), hashlib.sha1).digest()
        servers.append(IceServer(urls=urls, username=name, credential=base64.b64encode(digest).decode()))
    return servers


@router.get("/bookings/{booking_id}/call", response_model=CallOut)
def call_details(booking_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client, UserRole.therapist))) -> CallOut:
    booking, slot, profile = booking_for_participant(db, booking_id, user)
    opens, closes = _window(slot)
    with system_privileges(db):
        client, therapist = db.get(User, booking.client_id), db.get(User, profile.user_id)
        note_taker = db.scalar(select(SessionRecording.status).where(SessionRecording.booking_id == booking.id))
    other = therapist if user.role == UserRole.client else client
    sessions, notes = consent_text("online_sessions", user.language), consent_text("note_taker", user.language)
    return CallOut(booking_id=booking.id, client_id=booking.client_id, starts_at=slot.starts_at, ends_at=slot.ends_at, opens_at=opens, closes_at=closes,
                   is_open=opens <= _now() <= closes, other_name=(other.name if other else None) or "",
                   needs_consent=user.role == UserRole.client and not has_consent(db, user.id, "online_sessions"),
                   consent_title=sessions["title"], consent_text=sessions["text"], note_taker=note_taker,
                   note_taker_title=notes["title"], note_taker_text=notes["text"], ice_servers=ice_servers(user.id))


# ---------- the WebSocket ----------

class CallDenied(Exception):
    def __init__(self, code: int, reason: str) -> None:
        super().__init__(reason)
        self.code, self.reason = code, reason


def _authorise(token: str | None, booking_id: int) -> tuple[int, Role]:
    """Who is this, and may they be in this call right now? Repeated during the call."""
    if not token:
        raise CallDenied(4401, "Please log in")
    with SessionLocal() as db:
        db.info["rls"] = ANON_CONTEXT
        try:
            user, _ = _user_for_token(db, token)
            if needs_two_step(db, user):
                raise CallDenied(4403, TWO_STEP_FIRST)
            if user.role not in (UserRole.client, UserRole.therapist):
                raise CallDenied(4403, "Access denied")
            _, slot, _ = booking_for_participant(db, booking_id, user)
        except HTTPException as exc:
            raise CallDenied(4401 if exc.status_code == 401 else 4403, str(exc.detail)) from exc
        opens, closes = _window(slot)
        if not opens <= _now() <= closes:
            raise CallDenied(4425, "The session room is not open")
        if user.role == UserRole.client and not has_consent(db, user.id, "online_sessions"):
            raise CallDenied(4428, "Please agree to online sessions first")
        return user.id, "client" if user.role == UserRole.client else "therapist"


def _mark(booking_id: int, **times: datetime) -> None:
    """Attendance: the first time each thing happened, except the end, which is the last."""
    with SessionLocal() as db:
        locked = select(CallSession).where(CallSession.booking_id == booking_id).with_for_update()
        row = db.scalar(locked)
        if row is None:
            found = db.execute(select(Booking.client_id, TherapistProfile.user_id).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id)
                               .join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id).where(Booking.id == booking_id)).one()
            row = CallSession(booking_id=booking_id, client_id=found[0], therapist_user_id=found[1])
            db.add(row)
            try:
                db.flush()
            except IntegrityError:  # the other person joined at the same moment and added it first
                db.rollback()
                row = db.scalars(locked).one()
        for field, value in times.items():
            if field == "ended_at" or getattr(row, field) is None:
                setattr(row, field, value)
        db.commit()


def _key(booking_id: int, what: str) -> str:
    """Redis channels are shared by all its databases, so the name carries the database number."""
    return f"call:{urlsplit(redis_url()).path.strip('/') or 0}:{booking_id}:{what}"


def notify(booking_id: int, body: dict[str, Any], to: str = "all") -> None:
    """Tell the people in a call that something changed. Missing it is harmless: pages also read the state when they load."""
    client = get_redis()
    if client is None:
        return
    try:
        client.publish(_key(booking_id, "bus"), json.dumps({"to": to, "body": body}))
    except Exception:
        log.warning("call notice not delivered")


class _Room:
    """One person's connection to one call."""

    def __init__(self, ws: WebSocket, r: Any, booking_id: int, role: Role) -> None:
        self.ws, self.r, self.booking_id, self.role = ws, r, booking_id, role
        self.conn = uuid4().hex

    def key(self, what: str) -> str:
        return _key(self.booking_id, what)

    async def publish(self, body: dict[str, Any], to: str = "all", **extra: Any) -> None:
        await self.r.publish(self.key("bus"), json.dumps({"to": to, "body": body, **extra}))

    async def state(self) -> dict[str, Any]:
        therapist, client, admitted = await self.r.mget(self.key("therapist"), self.key("client"), self.key("admitted"))
        # `pair` changes whenever either browser reconnects, which tells the therapist's browser to start a fresh connection
        return {"type": "state", "therapist": bool(therapist), "client": bool(client), "admitted": bool(admitted), "pair": f"{therapist}:{client}"}

    async def enter(self) -> None:
        await run_in_threadpool(_mark, self.booking_id, **{f"{self.role}_joined_at": _now()})
        await self.r.set(self.key(self.role), self.conn, ex=PRESENCE_TTL)
        await self.publish({"type": "replaced"}, to=self.role, unless=self.conn)
        await self.publish(await self.state())

    async def leave(self) -> None:
        if await self.r.get(self.key(self.role)) == self.conn:
            await self.r.delete(self.key(self.role))
            await self.publish(await self.state())

    async def handle(self, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "ping":
            await self.r.set(self.key(self.role), self.conn, ex=PRESENCE_TTL)
        elif kind == "signal":
            if await self.r.get(self.key("admitted")):  # nothing reaches the other side from the waiting room
                await self.publish({"type": "signal", "data": message.get("data")}, to="client" if self.role == "therapist" else "therapist")
        elif self.role == "therapist" and kind == "admit":
            await self.r.set(self.key("admitted"), "1", ex=ROOM_TTL)
            await run_in_threadpool(_mark, self.booking_id, started_at=_now())
            await self.publish(await self.state())
        elif self.role == "therapist" and kind in ("hold", "end"):  # back to the waiting room, or finish for both
            await self.r.delete(self.key("admitted"))
            if kind == "end":
                await run_in_threadpool(_mark, self.booking_id, ended_at=_now())
                await self.publish({"type": "ended"})
            else:
                await self.publish(await self.state())

    async def deliver(self, pubsub: Any) -> None:
        async for item in pubsub.listen():
            if item["type"] != "message":
                continue
            message = json.loads(item["data"])
            if message["to"] not in ("all", self.role) or message.get("unless") == self.conn:
                continue
            await self.ws.send_text(json.dumps(message["body"]))  # escaped, so no text can break the line
            if message["body"]["type"] == "replaced":
                return


class RoomLike(Protocol):
    """What `serve` needs from a room. groupcalls.py has the other kind."""
    ws: WebSocket
    r: Any
    conn: str

    def key(self, what: str) -> str: ...
    async def enter(self) -> None: ...
    async def leave(self) -> None: ...
    async def handle(self, message: dict[str, Any]) -> None: ...
    async def deliver(self, pubsub: Any) -> None: ...


@router.websocket("/bookings/{booking_id}/call")
async def call_socket(ws: WebSocket, booking_id: int) -> None:
    await serve(ws, lambda token: _authorise(token, booking_id), lambda r, who: _Room(ws, r, booking_id, who[1]))


async def serve(ws: WebSocket, authorise: Callable[[str | None], Any], make_room: Callable[[Any, Any], RoomLike]) -> None:
    """One person's WebSocket, from the login check to hanging up. `authorise` runs again every minute."""
    if not is_our_origin(ws):  # browsers send cookies with WebSockets from any site
        await ws.close(code=4403)
        return
    await ws.accept()
    token = ws.cookies.get(COOKIE) or (ws.headers.get("authorization", "").removeprefix("Bearer ") or None)
    try:
        who = await run_in_threadpool(authorise, token)
    except CallDenied as exc:
        await ws.close(code=exc.code, reason=exc.reason)
        return
    if not redis_url():
        await ws.close(code=1013, reason="Video is not available right now")
        return
    r = aioredis.Redis.from_url(redis_url(), decode_responses=True, socket_connect_timeout=2)
    room = make_room(r, who)
    pubsub = r.pubsub()
    tasks: list[asyncio.Task] = []
    code, reason = 1000, ""
    try:
        await pubsub.subscribe(room.key("bus"))
        tasks = [asyncio.create_task(room.deliver(pubsub)), asyncio.create_task(_read(room, lambda: authorise(token)))]
        await room.enter()
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except WebSocketDisconnect:
        code = 0
    except CallDenied as exc:
        code, reason = exc.code, exc.reason
    except (aioredis.RedisError, OSError):
        log.warning("call dropped: Redis unavailable")
        code, reason = 1013, "Video is not available right now"
    finally:
        with anyio.CancelScope(shield=True):  # leaving must complete even while the server is shutting down
            await _hang_up(room, tasks, pubsub, code, reason)


async def _hang_up(room: RoomLike, tasks: list[asyncio.Task], pubsub: Any, code: int, reason: str) -> None:
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    try:
        await room.leave()
        await pubsub.aclose()
        await room.r.aclose()
    except (aioredis.RedisError, OSError):
        pass
    if code:
        try:
            await room.ws.close(code=code, reason=reason)
        except RuntimeError:  # the browser closed it first
            pass


async def _read(room: RoomLike, recheck: Callable[[], Any]) -> None:
    checked = minute = time.monotonic()
    count = 0
    while True:
        raw = await room.ws.receive_text()
        now = time.monotonic()
        if now - minute > 60:
            minute, count = now, 0
        count += 1
        if len(raw) > MAX_MESSAGE or count > MAX_MESSAGES_PER_MINUTE:
            raise CallDenied(1009, "Too much data")
        if now - checked > RECHECK_SECONDS:  # signed out, cancelled or over time since they joined
            await run_in_threadpool(recheck)
            checked = now
        try:
            message = json.loads(raw)
        except ValueError:
            continue
        if isinstance(message, dict):
            await room.handle(message)
