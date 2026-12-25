"""Before a session the client says what they want from it; afterwards they say how it was. Both go to the therapist, because
a therapist who hears early that something is not working can put it right. The numbers are compared only with the same
client's earlier answers. They are about the session, never a measure of the person or a public rating."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.auth import require_roles, require_therapist_of_client
from backend.app.bookings import booking_for_participant
from backend.app.clinical import raise_risk_alert, scan_client_text
from backend.app.db import get_db
from backend.app.models import AvailabilitySlot, Booking, SessionCheck, User, UserRole
from backend.app.notifications import notify_user
from backend.app.ratelimit import client_rate_limit
from backend.app.safety import crisis_message
from backend.app.schemas import BaseModel

router = APIRouter(tags=["session checks"])
client_only = require_roles(UserRole.client)
QUESTIONS = ("heard", "topic", "fit", "overall")  # the wording is in the interface, in both languages
RATE_DAYS = 30
LOW, DROP = 3.0, 1.0


class AgendaIn(BaseModel):
    text: str = Field(max_length=1000)


class FeedbackIn(BaseModel):
    ratings: list[Annotated[int, Field(ge=1, le=5)]] = Field(min_length=len(QUESTIONS), max_length=len(QUESTIONS))
    comment: str = Field(default="", max_length=1000)


class CheckOut(BaseModel):
    agenda: str = ""
    ratings: list[int] | None = None
    comment: str = ""
    can_write: bool  # the session is not over
    can_rate: bool  # it is, and not long ago


class CheckSavedOut(BaseModel):
    status: Literal["saved", "crisis"]
    message: str | None = None


class TherapistCheck(BaseModel):
    booking_id: int
    starts_at: datetime
    agenda: str = ""
    ratings: list[int] | None = None
    average: float | None = None
    comment: str = ""
    flag: Literal["low", "drop"] | None = None


class TherapistChecksOut(BaseModel):
    items: list[TherapistCheck]  # newest session first


def _own(db: Session, booking_id: int, user: User) -> tuple[Booking, AvailabilitySlot, int, SessionCheck | None]:
    booking, slot, profile = booking_for_participant(db, booking_id, user)
    return booking, slot, profile.user_id, db.scalar(select(SessionCheck).where(SessionCheck.booking_id == booking.id))


def _can_rate(slot: AvailabilitySlot, now: datetime) -> bool:
    return slot.ends_at <= now < slot.ends_at + timedelta(days=RATE_DAYS)


def _crisis(db: Session, user: User, therapist: int, source: str, hit: dict) -> CheckSavedOut:
    raise_risk_alert(db, therapist_user_id=therapist, client_id=user.id, source=source, source_id=None, match=hit["match"], text=hit["text"])
    db.commit()
    return CheckSavedOut(status="crisis", message=crisis_message(user.language))


def _save(db: Session, row: SessionCheck, kind: str, therapist: int) -> CheckSavedOut:
    db.add(row)
    notify_user(db, therapist, kind, f"/therapist/bookings/{row.booking_id}")
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="This was just saved from somewhere else. Please open the page again.") from exc
    return CheckSavedOut(status="saved")


@router.get("/client/bookings/{booking_id}/check", dependencies=[Depends(client_rate_limit)], response_model=CheckOut)
def my_check(booking_id: int, db: Session = Depends(get_db), user: User = Depends(client_only)) -> CheckOut:
    _, slot, _, row = _own(db, booking_id, user)
    now = datetime.now(timezone.utc)
    return CheckOut(agenda=(row and row.agenda) or "", ratings=row.ratings if row else None, comment=(row and row.comment) or "",
                    can_write=slot.ends_at > now, can_rate=_can_rate(slot, now))


@router.put("/client/bookings/{booking_id}/agenda", dependencies=[Depends(client_rate_limit)], response_model=CheckSavedOut)
def set_agenda(booking_id: int, payload: AgendaIn, db: Session = Depends(get_db), user: User = Depends(client_only)) -> CheckSavedOut:
    booking, slot, therapist, row = _own(db, booking_id, user)
    hit = scan_client_text(payload.text)  # first: a crisis is answered even when the text can no longer be saved
    if hit is not None:
        return _crisis(db, user, therapist, "session_agenda", hit)
    if slot.ends_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=409, detail="This session is over")
    row = row or SessionCheck(booking_id=booking.id, client_id=user.id, therapist_user_id=therapist)
    row.agenda = payload.text.strip() or None
    return _save(db, row, "session_agenda", therapist)


@router.put("/client/bookings/{booking_id}/feedback", dependencies=[Depends(client_rate_limit)], response_model=CheckSavedOut)
def give_feedback(booking_id: int, payload: FeedbackIn, db: Session = Depends(get_db), user: User = Depends(client_only)) -> CheckSavedOut:
    booking, slot, therapist, row = _own(db, booking_id, user)
    hit = scan_client_text(payload.comment)
    if hit is not None:
        return _crisis(db, user, therapist, "session_feedback", hit)
    now = datetime.now(timezone.utc)
    if not _can_rate(slot, now):
        raise HTTPException(status_code=409, detail=f"You can do this after the session, for {RATE_DAYS} days")
    row = row or SessionCheck(booking_id=booking.id, client_id=user.id, therapist_user_id=therapist)
    row.ratings, row.comment, row.rated_at = payload.ratings, payload.comment.strip() or None, now
    return _save(db, row, "session_feedback", therapist)


def checks_of(db: Session, client_id: int, therapist_user_id: int) -> list[TherapistCheck]:
    rows = db.execute(select(SessionCheck, AvailabilitySlot.starts_at).join(Booking, Booking.id == SessionCheck.booking_id).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id)
                      .where(SessionCheck.client_id == client_id, SessionCheck.therapist_user_id == therapist_user_id, Booking.status != "cancelled").order_by(AvailabilitySlot.starts_at)).all()
    items: list[TherapistCheck] = []
    before: list[float] = []
    for r, starts in rows:
        average = sum(r.ratings) / len(r.ratings) if r.ratings else None
        flag: Literal["low", "drop"] | None = None
        if r.ratings and average is not None:
            usual = sum(before) / len(before) if before else None
            flag = "drop" if usual is not None and usual - average >= DROP else "low" if average <= LOW or min(r.ratings) <= 2 else None
            before.append(average)
        items.append(TherapistCheck(booking_id=r.booking_id, starts_at=starts, agenda=r.agenda or "", ratings=r.ratings, average=round(average, 1) if average is not None else None,
                                    comment=r.comment or "", flag=flag))
    return items[::-1]


@router.get("/clients/{client_id}/session-checks", response_model=TherapistChecksOut)
def client_checks(client_id: int, db: Session = Depends(get_db), user: User = Depends(require_therapist_of_client)) -> TherapistChecksOut:
    return TherapistChecksOut(items=checks_of(db, client_id, user.id))
