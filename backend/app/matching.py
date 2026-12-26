"""Finding a therapist by answering a few choices. No free text, no AI, no account, and nothing is saved.

Every result says which wishes it meets and which it does not. The order is the number of wishes met, then who is free
soonest. Ratings, prices and commercial terms never change the order."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.bookings import public_therapist_query, slot_is_busy, slot_is_taken, therapist_payload
from backend.app.db import get_db, system_privileges
from backend.app.models import AvailabilitySlot, TherapistProfile
from backend.app.ratelimit import rate_limit
from backend.app.schemas import BaseModel, PublicTherapist

router = APIRouter(tags=["matching"])
match_limit = rate_limit("match", "RATE_LIMIT_MATCH_PER_MIN", 20)
IST, SHOWN, AHEAD_DAYS = ZoneInfo("Asia/Kolkata"), 6, 14

Concern = Literal["anxiety", "low_mood", "sleep", "work_study", "relationships", "family", "grief", "change", "self_worth"]
# What therapists write as their specialisations, grouped under the everyday words a visitor chooses from.
WORDS: dict[str, tuple[str, ...]] = {
    "anxiety": ("anxi", "panic", "worry", "stress", "phobia", "ocd"),
    "low_mood": ("mood", "motivation", "depress", "burnout"),
    "sleep": ("sleep", "insomnia"),
    "work_study": ("work", "burnout", "exam", "student", "career", "stress"),
    "relationships": ("relationship", "couple", "marriage", "marital"),
    "family": ("family", "parent", "perinatal", "caregiver", "child"),
    "grief": ("grief", "bereave", "loss", "trauma"),
    "change": ("transition", "adjust", "career", "young adult"),
    "self_worth": ("self", "perfection", "confidence", "criticism"),
}


class MatchIn(BaseModel):
    concerns: list[Concern] = Field(default_factory=list, max_length=3)
    language: Literal["en", "hi"] | None = None
    max_fee: int | None = Field(default=None, ge=0, le=100_000)
    time: Literal["morning", "afternoon", "evening", "weekend"] | None = None
    format: Literal["online", "in_person"] | None = None
    practice_id: int | None = None  # on a practice's own web address


class Reason(BaseModel):
    kind: Literal["concern", "language", "fee", "time", "format"]
    met: bool
    concern: Concern | None = None


class Match(BaseModel):
    therapist: PublicTherapist
    reasons: list[Reason]
    next_free: datetime | None  # the soonest open time, at the time of day asked for when there is one


class MatchOut(BaseModel):
    items: list[Match]


def _fits(at: datetime, wanted: str | None) -> bool:
    local = at.astimezone(IST)
    return wanted is None or (local.weekday() >= 5 if wanted == "weekend" else wanted == ("morning" if local.hour < 12 else "afternoon" if local.hour < 17 else "evening"))


@router.post("/match", dependencies=[Depends(match_limit)], response_model=MatchOut)
def match(payload: MatchIn, db: Session = Depends(get_db)) -> MatchOut:
    query = public_therapist_query(db)
    if payload.practice_id is not None:
        query = query.filter(TherapistProfile.practice_id == payload.practice_id)
    rows = query.all()
    now = datetime.now(timezone.utc)
    free: dict[int, list[datetime]] = {}
    with system_privileges(db):  # only open times leave this block, as on a therapist's own page
        for therapist_id, starts in db.execute(select(AvailabilitySlot.therapist_id, AvailabilitySlot.starts_at).where(
                AvailabilitySlot.therapist_id.in_([p.id for p, _, _ in rows]), AvailabilitySlot.starts_at > now, AvailabilitySlot.starts_at < now + timedelta(days=AHEAD_DAYS),
                AvailabilitySlot.withdrawn_at.is_(None), ~slot_is_taken(), ~slot_is_busy()).order_by(AvailabilitySlot.starts_at)):
            free.setdefault(therapist_id, []).append(starts)
    found: list[Match] = []
    for profile, user, practice in rows:
        skills = " | ".join(profile.specialisations or []).lower()
        reasons = [Reason(kind="concern", concern=c, met=any(w in skills for w in WORDS[c])) for c in dict.fromkeys(payload.concerns)]
        if payload.language:
            reasons.append(Reason(kind="language", met=payload.language in (profile.languages or [])))
        if payload.max_fee is not None:
            reasons.append(Reason(kind="fee", met=profile.fee is not None and profile.fee <= payload.max_fee))
        if payload.format:
            reasons.append(Reason(kind="format", met=payload.format in (practice.session_formats or [])))
        times = free.get(profile.id, [])
        fitting = [t for t in times if _fits(t, payload.time)]
        if payload.time:
            reasons.append(Reason(kind="time", met=bool(fitting)))
        found.append(Match(therapist=PublicTherapist.model_validate(therapist_payload(profile, user, practice)), reasons=reasons, next_free=next(iter(fitting or times), None)))
    if payload.concerns:  # someone who works with none of what was asked for is not a match
        found = [m for m in found if any(r.met for r in m.reasons if r.kind == "concern")]
    far = now + timedelta(days=365)
    found.sort(key=lambda m: (-sum(r.met for r in m.reasons), m.next_free or far, m.therapist.id))
    return MatchOut(items=found[:SHOWN])
