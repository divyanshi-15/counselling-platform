"""The video room of an online group. Every browser connects to every other one directly, so this only passes introductions
between named connections. Members wait until the therapist opens the room; the therapist can remove someone or end it for all.
Members are known to each other by their chosen name and a random connection id, never by an account id."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, WebSocket
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth import TWO_STEP_FIRST, _user_for_token, needs_two_step, require_roles
from backend.app.calls import PRESENCE_TTL, ROOM_TTL, CallDenied, IceServer, _key, _now, _window, ice_servers, serve
from backend.app.consents import consent_text, has_consent
from backend.app.db import ANON_CONTEXT, SessionLocal, get_db, system_privileges
from backend.app.models import Group, GroupMeeting, GroupMember, User, UserRole
from backend.app.schemas import BaseModel

router = APIRouter(tags=["groups"])


class GroupCallOut(BaseModel):
    meeting_id: int
    title: str
    starts_at: datetime
    ends_at: datetime
    opens_at: datetime
    is_open: bool
    my_name: str
    needs_consent: bool
    consent_title: str
    consent_text: str
    ice_servers: list[IceServer]


@dataclass(frozen=True)
class Seat:
    user_id: int
    name: str
    host: bool


def _seat(db: Session, meeting_id: int, user: User) -> tuple[GroupMeeting, Group, Seat]:
    """The therapist who runs the group, or a current member. Anyone else is told it does not exist."""
    with system_privileges(db):  # a member keeps their group even if the practice is later unlisted; access is decided just below
        meeting = db.get(GroupMeeting, meeting_id)
        group = db.get(Group, meeting.group_id) if meeting is not None else None
        if meeting is not None and group is not None:
            if user.role == UserRole.therapist and group.therapist_user_id == user.id:
                seat = Seat(user.id, user.name or "", True)
            else:
                member = db.scalar(select(GroupMember).where(GroupMember.group_id == group.id, GroupMember.client_id == user.id, GroupMember.status == "joined"))
                if member is None or user.role != UserRole.client:
                    raise HTTPException(status_code=404, detail="Meeting not found")
                seat = Seat(user.id, member.shown_name, False)
            if meeting.cancelled_at is not None:
                raise HTTPException(status_code=409, detail="This meeting was cancelled")
            if group.place is not None:
                raise HTTPException(status_code=409, detail="This group meets in person")
            return meeting, group, seat
    raise HTTPException(status_code=404, detail="Meeting not found")


@router.get("/group-meetings/{meeting_id}/call", response_model=GroupCallOut)
def group_call_details(meeting_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client, UserRole.therapist))) -> GroupCallOut:
    meeting, group, seat = _seat(db, meeting_id, user)
    opens, closes = _window(meeting)
    text = consent_text("online_sessions", user.language)
    return GroupCallOut(meeting_id=meeting.id, title=group.title, starts_at=meeting.starts_at, ends_at=meeting.ends_at, opens_at=opens, is_open=opens <= _now() <= closes,
                        my_name=seat.name, needs_consent=not seat.host and not has_consent(db, user.id, "online_sessions"), consent_title=text["title"], consent_text=text["text"],
                        ice_servers=ice_servers(user.id))


def _authorise(token: str | None, meeting_id: int) -> Seat:
    if not token:
        raise CallDenied(4401, "Please log in")
    with SessionLocal() as db:
        db.info["rls"] = ANON_CONTEXT
        try:
            user, _ = _user_for_token(db, token)
            if needs_two_step(db, user):
                raise CallDenied(4403, TWO_STEP_FIRST)
            meeting, _, seat = _seat(db, meeting_id, user)
        except HTTPException as exc:
            raise CallDenied(4401 if exc.status_code == 401 else 4403, str(exc.detail)) from exc
        opens, closes = _window(meeting)
        if not opens <= _now() <= closes:
            raise CallDenied(4425, "The session room is not open")
        if not seat.host and not has_consent(db, user.id, "online_sessions"):
            raise CallDenied(4428, "Please agree to online sessions first")
        return seat


class GroupRoom:
    """One person's connection. Presence is one Redis hash: connection id -> who it is and when it was last heard from."""

    def __init__(self, ws: WebSocket, r: Any, meeting_id: int, seat: Seat) -> None:
        self.ws, self.r, self.meeting_id, self.seat = ws, r, meeting_id, seat
        self.conn = uuid4().hex

    def key(self, what: str) -> str:
        return _key(self.meeting_id, f"group:{what}")

    async def publish(self, body: dict[str, Any], to: str = "all") -> None:
        await self.r.publish(self.key("bus"), json.dumps({"to": to, "body": body}))

    async def people(self) -> dict[str, dict[str, Any]]:
        rows = {c: json.loads(v) for c, v in (await self.r.hgetall(self.key("people"))).items()}
        return {c: p for c, p in rows.items() if p["at"] > time.time() - PRESENCE_TTL}

    async def is_open(self, people: dict[str, dict[str, Any]]) -> bool:
        """Only while the therapist is in the room: members are never left alone together."""
        return any(p["host"] for p in people.values()) and bool(await self.r.get(self.key("open")))

    async def here(self) -> None:
        await self.r.hset(self.key("people"), self.conn, json.dumps({"user": self.seat.user_id, "name": self.seat.name, "host": self.seat.host, "at": time.time()}))
        await self.r.expire(self.key("people"), ROOM_TTL)

    async def announce(self) -> None:
        people = await self.people()
        await self.publish({"type": "state", "open": await self.is_open(people),
                            "people": [{"id": c, "name": p["name"], "host": p["host"]} for c, p in sorted(people.items())]})

    async def enter(self) -> None:
        if await self.r.sismember(self.key("removed"), self.seat.user_id):
            raise CallDenied(4403, "The therapist has removed you from this meeting")
        for conn, person in (await self.people()).items():
            if person["user"] == self.seat.user_id:  # the same person in another tab: this one takes over
                await self.r.hdel(self.key("people"), conn)
                await self.publish({"type": "replaced"}, to=conn)
        await self.here()
        await self.ws.send_json({"type": "you", "id": self.conn})
        if self.seat.host:
            await self.r.set(self.key("open"), "1", ex=ROOM_TTL)
        await self.announce()

    async def leave(self) -> None:
        if await self.r.hdel(self.key("people"), self.conn):
            await self.announce()

    async def handle(self, message: dict[str, Any]) -> None:
        kind, to = message.get("type"), message.get("to")
        if kind == "ping":
            known = await self.people()
            await self.here()
            if self.conn not in known:
                await self.announce()
        elif kind == "signal" and isinstance(to, str) and to != self.conn:
            people = await self.people()
            if to in people and await self.is_open(people):  # nothing passes between people who are still waiting
                await self.publish({"type": "signal", "from": self.conn, "data": message.get("data")}, to=to)
        elif self.seat.host and kind == "remove" and isinstance(to, str):
            person = (await self.people()).get(to)
            if person is not None and not person["host"]:
                await self.r.sadd(self.key("removed"), person["user"])
                await self.r.expire(self.key("removed"), ROOM_TTL)
                await self.r.hdel(self.key("people"), to)
                await self.publish({"type": "removed"}, to=to)
                await self.announce()
        elif self.seat.host and kind == "end":
            await self.r.delete(self.key("open"))
            await self.publish({"type": "ended"})

    async def deliver(self, pubsub: Any) -> None:
        async for item in pubsub.listen():
            if item["type"] != "message":
                continue
            message = json.loads(item["data"])
            if message["to"] not in ("all", self.conn):
                continue
            await self.ws.send_text(json.dumps(message["body"]))  # escaped, so no text can break the line
            if message["body"]["type"] in ("replaced", "removed", "ended"):
                return


@router.websocket("/group-meetings/{meeting_id}/call")
async def group_call_socket(ws: WebSocket, meeting_id: int) -> None:
    await serve(ws, lambda token: _authorise(token, meeting_id), lambda r, seat: GroupRoom(ws, r, meeting_id, seat))
