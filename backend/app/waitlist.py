"""Waiting for a free time with a therapist. Everyone whose days and times match is told at the same moment; the first to book
gets it. Booking with the therapist ends the wait."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app import outbox
from backend.app.auth import require_roles
from backend.app.bookings import client_change_notice, public_therapist_query, slot_is_busy, slot_is_taken
from backend.app.db import get_db, system_privileges
from backend.app.models import AvailabilitySlot, TherapistProfile, User, UserRole, WaitlistEntry
from backend.app.notifications import notify_user
from backend.app.ratelimit import client_rate_limit
from backend.app.schemas import BaseModel

router = APIRouter(tags=["waitlist"])
IST = timezone(timedelta(hours=5, minutes=30))
Part = Literal["morning", "afternoon", "evening"]
EMAIL_EVERY = timedelta(hours=6)
EMAIL = {"en": ("A time has opened up", "A time you were waiting for is free. Log in to Saarthi to book it. Others may be waiting too, so it can go quickly.\n\nYou can leave the waitlist on the same page.\n"),
         "hi": ("एक समय खाली हुआ है", "जिस समय का आप इंतज़ार कर रहे थे, वह खाली है। बुक करने के लिए सारथी में लॉग इन करें। और लोग भी इंतज़ार में हो सकते हैं।\n\nआप उसी पेज पर प्रतीक्षा सूची छोड़ सकते हैं।\n")}


class WaitIn(BaseModel):
    days: list[int] = Field(default_factory=list, max_length=7)
    parts: list[Part] = Field(default_factory=list, max_length=3)


class WaitOut(BaseModel):
    waiting: bool
    days: list[int] = []
    parts: list[Part] = []


class WaitingClient(BaseModel):
    name: str
    days: list[int]
    parts: list[Part]
    since: datetime


class WaitingOut(BaseModel):
    items: list[WaitingClient]


def _part(at: datetime) -> str:
    hour = at.astimezone(IST).hour
    return "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"


def _matching(db: Session, entry: WaitlistEntry, now: datetime) -> list[AvailabilitySlot]:
    """Free times that suit them and that they could still cancel themselves. Ask with system privileges."""
    rows = db.scalars(select(AvailabilitySlot).join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id).where(
        TherapistProfile.user_id == entry.therapist_user_id, AvailabilitySlot.starts_at > now + client_change_notice(), AvailabilitySlot.withdrawn_at.is_(None), ~slot_is_taken(), ~slot_is_busy()))
    return [s for s in rows if (not entry.days or s.starts_at.astimezone(IST).weekday() in entry.days) and (not entry.parts or _part(s.starts_at) in entry.parts)]


def _entry(db: Session, client_id: int, therapist_user_id: int) -> WaitlistEntry | None:
    return db.scalar(select(WaitlistEntry).where(WaitlistEntry.client_id == client_id, WaitlistEntry.therapist_user_id == therapist_user_id))


def _therapist(db: Session, therapist_id: int) -> int:
    row = public_therapist_query(db, therapist_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Therapist not found")
    return row[0].user_id


@router.get("/therapists/me/waitlist", response_model=WaitingOut)
def who_is_waiting(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.therapist))) -> WaitingOut:
    rows = db.scalars(select(WaitlistEntry).where(WaitlistEntry.therapist_user_id == user.id).order_by(WaitlistEntry.created_at)).all()
    with system_privileges(db):  # they chose to tell this therapist that they are waiting; their name is all that adds
        names = {i: name for i, name in db.execute(select(User.id, User.name).where(User.id.in_([r.client_id for r in rows])))}
    return WaitingOut(items=[WaitingClient(name=names.get(r.client_id) or "", days=r.days, parts=r.parts, since=r.created_at) for r in rows])


@router.get("/therapists/{therapist_id}/waitlist", response_model=WaitOut)
def my_wait(therapist_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> WaitOut:
    row = _entry(db, user.id, _therapist(db, therapist_id))
    return WaitOut(waiting=False) if row is None else WaitOut(waiting=True, days=row.days, parts=row.parts)


@router.put("/therapists/{therapist_id}/waitlist", dependencies=[Depends(client_rate_limit)], response_model=WaitOut)
def wait(therapist_id: int, payload: WaitIn, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> WaitOut:
    if any(d not in range(7) for d in payload.days):
        raise HTTPException(status_code=422, detail="Days must be 0 (Monday) to 6 (Sunday)")
    therapist = _therapist(db, therapist_id)
    row = _entry(db, user.id, therapist) or WaitlistEntry(client_id=user.id, therapist_user_id=therapist)
    row.days, row.parts = sorted(set(payload.days)), sorted(set(payload.parts))
    with system_privileges(db):  # the times on the page right now are not news
        row.known_slots = [s.id for s in _matching(db, row, datetime.now(timezone.utc))]
    db.add(row)
    try:
        db.commit()
    except IntegrityError:  # two taps at once
        db.rollback()
        return wait(therapist_id, payload, db, user)
    return WaitOut(waiting=True, days=row.days, parts=row.parts)


@router.delete("/therapists/{therapist_id}/waitlist", response_model=WaitOut)
def stop_waiting(therapist_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> WaitOut:
    profile = db.get(TherapistProfile, therapist_id)
    if profile is not None:
        end_wait(db, user.id, profile.user_id)
        db.commit()
    return WaitOut(waiting=False)


def end_wait(db: Session, client_id: int, therapist_user_id: int) -> None:
    db.execute(delete(WaitlistEntry).where(WaitlistEntry.client_id == client_id, WaitlistEntry.therapist_user_id == therapist_user_id))


def tell_waiting_clients(db: Session, now: datetime | None = None) -> int:
    """Every few minutes, from the worker. A time that was taken and opens again counts as new."""
    now, told = now or datetime.now(timezone.utc), 0
    for entry in db.scalars(select(WaitlistEntry).order_by(WaitlistEntry.id).with_for_update(skip_locked=True)).all():
        free = [s.id for s in _matching(db, entry, now)]
        if set(free) - set(entry.known_slots):
            profile = db.scalars(select(TherapistProfile).where(TherapistProfile.user_id == entry.therapist_user_id)).one()
            client = db.get_one(User, entry.client_id)
            if client.is_active and public_therapist_query(db, profile.id).first() is not None:
                notify_user(db, client.id, "slot_open", f"/client/book/{profile.id}")
                if entry.emailed_at is None or entry.emailed_at < now - EMAIL_EVERY:
                    subject, body = EMAIL["hi" if client.language == "hi" else "en"]
                    outbox.add(db, "email", f"waitlist:{entry.id}:{int(now.timestamp())}", {"to": client.email, "subject": subject, "body": body})
                    entry.emailed_at = now
                told += 1
        if free != entry.known_slots:
            entry.known_slots = free
    db.commit()
    return told
