"""A care record that belongs to the client. They choose what goes in, see exactly what the other person will see, and give
out a link and a PIN. It is a copy made at that moment; it stops working when they say so, or when it expires.

It holds only what the client can already see themselves. A therapist's notes, plan and briefings are never part of it."""
from __future__ import annotations

import hashlib
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth import hash_password, require_roles, verify_password
from backend.app.billing import IST
from backend.app.bookings import CANCELLED
from backend.app.clinical import mood_trend, raise_risk_alert, scan_client_text
from backend.app.db import get_db, system_privileges
from backend.app.instruments import INSTRUMENTS
from backend.app.models import (
    Assessment,
    Assignment,
    AuditLog,
    AvailabilitySlot,
    Booking,
    CareShare,
    Exercise,
    Practice,
    TherapistProfile,
    User,
    UserRole,
)
from backend.app.notifications import notify_user
from backend.app.ratelimit import client_rate_limit, invite_rate_limit
from backend.app.safety import crisis_message
from backend.app.schemas import BaseModel
from backend.app.screening import _treating_therapists
from backend.app.signin import public_base

router = APIRouter(tags=["care record"])
client_only = require_roles(UserRole.client)
Part = Literal["sessions", "scores", "mood", "exercises"]
MAX_SHARES, MAX_WRONG_PINS = 10, 5


class RecordIn(BaseModel):
    parts: list[Part] = Field(default_factory=list, max_length=4)
    words: str = Field(default="", max_length=3000)  # what the client wants the reader to know


class ShareIn(RecordIn):
    label: str = Field(min_length=1, max_length=80)
    days: int = Field(default=14, ge=1, le=60)


class CareWith(BaseModel):
    therapist: str
    practice: str
    sessions: int
    first: date
    last: date


class Score(BaseModel):
    name: str
    total: int
    highest: int
    taken_on: date


class Mood(BaseModel):
    days: int
    entries: int
    mood: float | None
    sleep_hours: float | None


class DoneExercise(BaseModel):
    title: str
    done: bool


class CareRecord(BaseModel):
    name: str
    made_on: date
    words: str = ""
    sessions: list[CareWith] | None = None  # None: the client left this part out
    scores: list[Score] | None = None
    mood: Mood | None = None
    exercises: list[DoneExercise] | None = None


class ShareMadeOut(BaseModel):
    status: Literal["made", "crisis"]
    message: str | None = None
    link: str | None = None  # the link and the PIN are shown once
    pin: str | None = None


class ShareItem(BaseModel):
    id: int
    label: str
    created_at: datetime
    expires_at: datetime
    opened: int
    last_opened_at: datetime | None
    locked: bool  # too many wrong PINs


class SharesOut(BaseModel):
    items: list[ShareItem]


class OpenIn(BaseModel):
    token: str = Field(min_length=20, max_length=100)
    pin: str = Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def build(db: Session, user: User, wanted: RecordIn) -> CareRecord:
    out = CareRecord(name=user.name or "", made_on=_now().astimezone(IST).date(), words=wanted.words.strip())
    if "sessions" in wanted.parts:
        with system_privileges(db):  # their own sessions, also where the practice is no longer listed
            rows = db.execute(select(User.name, Practice.name, func.count(Booking.id), func.min(AvailabilitySlot.starts_at), func.max(AvailabilitySlot.starts_at))
                              .select_from(Booking).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id).join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id)
                              .join(User, User.id == TherapistProfile.user_id).outerjoin(Practice, Practice.id == Booking.practice_id)
                              .where(Booking.client_id == user.id, Booking.status != CANCELLED, AvailabilitySlot.ends_at < _now())
                              .group_by(User.id, User.name, Practice.id, Practice.name).order_by(func.max(AvailabilitySlot.starts_at).desc())).all()
        out.sessions = [CareWith(therapist=t or "", practice=p or "", sessions=n, first=a.date(), last=b.date()) for t, p, n, a, b in rows]
    if "scores" in wanted.parts:
        out.scores = [Score(name=INSTRUMENTS[r.type].name, total=r.total, highest=INSTRUMENTS[r.type].options[-1][0] * len(INSTRUMENTS[r.type].items), taken_on=r.taken_at.date())
                      for r in db.scalars(select(Assessment).where(Assessment.client_id == user.id).order_by(Assessment.taken_at.desc()).limit(30)) if r.type in INSTRUMENTS]
    if "mood" in wanted.parts:
        trend = mood_trend(db, user.id, 30)
        out.mood = Mood(days=30, entries=trend["count"], mood=trend["avg_mood"], sleep_hours=trend["avg_sleep"])
    if "exercises" in wanted.parts:
        out.exercises = [DoneExercise(title=title, done=status == "completed") for title, status in db.execute(
            select(func.coalesce(Assignment.title, Exercise.title_en, "Task from your therapist"), Assignment.status).outerjoin(Exercise, Exercise.id == Assignment.exercise_id)
            .where(Assignment.client_id == user.id).order_by(Assignment.id.desc()).limit(50)).all()]
    return out


@router.post("/client/care-record/preview", dependencies=[Depends(client_rate_limit)], response_model=CareRecord)
def preview(payload: RecordIn, db: Session = Depends(get_db), user: User = Depends(client_only)) -> CareRecord:
    return build(db, user, payload)


@router.post("/client/care-record/shares", dependencies=[Depends(client_rate_limit)], response_model=ShareMadeOut)
def share(payload: ShareIn, db: Session = Depends(get_db), user: User = Depends(client_only)) -> ShareMadeOut:
    hit = scan_client_text([payload.words, payload.label])
    if hit is not None:
        with system_privileges(db):
            therapists = _treating_therapists(db, user.id)[:1]
            for t in therapists:
                raise_risk_alert(db, therapist_user_id=t, client_id=user.id, source="care_record", source_id=None, match=hit["match"], text=hit["text"])
            db.commit()
        return ShareMadeOut(status="crisis", message=crisis_message(user.language, alerted=bool(therapists)))
    if not payload.parts and not payload.words.strip():
        raise HTTPException(status_code=422, detail="Choose at least one part, or write something")
    live = db.scalar(select(func.count(CareShare.id)).where(CareShare.client_id == user.id, CareShare.expires_at > _now())) or 0
    if live >= MAX_SHARES:
        raise HTTPException(status_code=409, detail="You have ten open links. Stop one first.")
    token, pin = secrets.token_urlsafe(32), f"{secrets.randbelow(10**6):06d}"
    row = CareShare(client_id=user.id, label=payload.label.strip(), record=build(db, user, payload).model_dump(mode="json"), token_hash=hashlib.sha256(token.encode()).hexdigest(),
                    pin_hash=hash_password(pin), wrong_pins=0, opened=0, expires_at=_now() + timedelta(days=payload.days))
    db.add(row)
    db.flush()
    db.add(AuditLog(action="care_record.share", actor_id=user.id, entity_type="care_share", entity_id=row.id, details={"parts": sorted(payload.parts), "days": payload.days}))
    db.commit()
    return ShareMadeOut(status="made", link=f"{public_base()}/care-record#token={token}", pin=pin)


def _shares(db: Session, user: User) -> SharesOut:
    return SharesOut(items=[ShareItem(id=r.id, label=r.label, created_at=r.created_at, expires_at=r.expires_at, opened=r.opened, last_opened_at=r.last_opened_at, locked=r.wrong_pins >= MAX_WRONG_PINS)
                            for r in db.scalars(select(CareShare).where(CareShare.client_id == user.id, CareShare.expires_at > _now()).order_by(CareShare.id.desc()))])


@router.get("/client/care-record/shares", dependencies=[Depends(client_rate_limit)], response_model=SharesOut)
def my_shares(db: Session = Depends(get_db), user: User = Depends(client_only)) -> SharesOut:
    return _shares(db, user)


@router.delete("/client/care-record/shares/{share_id}", response_model=SharesOut)
def stop_sharing(share_id: int, db: Session = Depends(get_db), user: User = Depends(client_only)) -> SharesOut:
    row = db.scalar(select(CareShare).where(CareShare.id == share_id, CareShare.client_id == user.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Link not found")
    db.delete(row)  # the copy goes with it
    db.add(AuditLog(action="care_record.stop", actor_id=user.id, entity_type="care_share", entity_id=share_id, details={}))
    db.commit()
    return _shares(db, user)


@router.post("/care-record/open", dependencies=[Depends(invite_rate_limit)], response_model=CareRecord)
def open_record(payload: OpenIn, db: Session = Depends(get_db)) -> CareRecord:
    """Anyone with both the link and the PIN. Five wrong PINs lock it for good."""
    with system_privileges(db):
        row = db.scalar(select(CareShare).where(CareShare.token_hash == hashlib.sha256(payload.token.encode()).hexdigest()).with_for_update())
        if row is None or row.expires_at <= _now() or row.wrong_pins >= MAX_WRONG_PINS:
            raise HTTPException(status_code=410, detail="This link no longer works. Ask the person who sent it for a new one.")
        if not verify_password(payload.pin, row.pin_hash):
            row.wrong_pins += 1
            db.commit()
            raise HTTPException(status_code=403, detail="That PIN is not right")
        row.opened, row.last_opened_at, row.wrong_pins = row.opened + 1, _now(), 0
        notify_user(db, row.client_id, "record_opened", "/client/care-record")
        record: dict[str, Any] = row.record
        db.commit()
    return CareRecord.model_validate(record)


def delete_expired(db: Session) -> int:
    """Copies nobody can open any more are not kept."""
    rows = db.scalars(select(CareShare).where(CareShare.expires_at <= _now())).all()
    for row in rows:
        db.delete(row)
    db.commit()
    return len(rows)
