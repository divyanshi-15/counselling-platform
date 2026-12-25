"""Running a calendar: weekly working hours, time off, a client's own session list, and a calendar file for each session."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.auth import require_roles
from backend.app.billing import late_fee
from backend.app.bookings import CANCELLED, booking_for_participant, client_change_notice, is_late, slot_is_taken
from backend.app.db import get_db, system_privileges
from backend.app.groups import busy_with_groups
from backend.app.models import AvailabilitySlot, Booking, TherapistProfile, TherapistTimeOff, User, UserRole
from backend.app.ratelimit import client_rate_limit

router = APIRouter(tags=["schedule"])
IST = timezone(timedelta(hours=5, minutes=30))
therapist_only = require_roles(UserRole.therapist)


class WeeklyIn(BaseModel):
    days: list[int] = Field(min_length=1, max_length=7)  # 0 is Monday
    start: time
    end: time
    length_minutes: int = Field(default=50, ge=20, le=180)
    gap_minutes: int = Field(default=10, ge=0, le=120)
    weeks: int = Field(default=4, ge=1, le=12)

    @model_validator(mode="after")
    def _sane(self) -> WeeklyIn:
        if any(d not in range(7) for d in self.days):
            raise ValueError("days must be 0 (Monday) to 6 (Sunday)")
        minutes = (self.end.hour * 60 + self.end.minute) - (self.start.hour * 60 + self.start.minute)
        if minutes < self.length_minutes:
            raise ValueError("The hours are shorter than one session")
        return self


class WeeklyOut(BaseModel):
    added: int
    skipped: int  # overlapped something already in the calendar
    days_off: int = 0  # days left out because of time off


class TimeOffIn(BaseModel):
    first_day: date
    last_day: date

    @model_validator(mode="after")
    def _order(self) -> TimeOffIn:
        if not 0 <= (self.last_day - self.first_day).days <= 120:
            raise ValueError("Choose a last day on or after the first, at most 120 days later")
        if self.last_day.year > date.today().year + 3:
            raise ValueError("Choose days in the next three years")
        return self


class TimeOffOut(BaseModel):
    removed: int
    booked: int  # sessions that stay: the therapist moves or cancels those with the client


class TimeOffItem(BaseModel):
    id: int
    first_day: date
    last_day: date


class TimeOffList(BaseModel):
    items: list[TimeOffItem]


class ClientBooking(BaseModel):
    id: int
    status: str
    starts_at: datetime
    ends_at: datetime
    therapist_id: int
    therapist: str
    past: bool
    can_change: bool
    late_fee: int | None = None  # paise; cancelling is still possible for this much. 0: nothing more is charged, but nothing comes back


class ClientBookingsOut(BaseModel):
    items: list[ClientBooking]


def _my_profile(db: Session, user: User) -> TherapistProfile:
    row = db.scalar(select(TherapistProfile).where(TherapistProfile.user_id == user.id).with_for_update())  # one change to a calendar at a time
    if row is None:
        raise HTTPException(status_code=404, detail="Therapist profile not found")
    return row


@router.post("/therapists/me/availability/weekly", response_model=WeeklyOut)
def add_weekly_hours(payload: WeeklyIn, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> WeeklyOut:
    profile, now = _my_profile(db, user), datetime.now(timezone.utc)
    today = now.astimezone(IST).date()
    off = [(o.first_day, o.last_day) for o in _time_off(db, user, today)]
    wanted: list[tuple[datetime, datetime]] = []
    away: set[date] = set()
    for offset in range(payload.weeks * 7):
        day = today + timedelta(days=offset)
        if day.weekday() not in payload.days:
            continue
        if any(first <= day <= last for first, last in off):
            away.add(day)
            continue
        at, close = (datetime.combine(day, t, tzinfo=IST).astimezone(timezone.utc) for t in (payload.start, payload.end))
        while at + timedelta(minutes=payload.length_minutes) <= close:
            if at > now:
                wanted.append((at, at + timedelta(minutes=payload.length_minutes)))
            at += timedelta(minutes=payload.length_minutes + payload.gap_minutes)
    if len(wanted) > 1000:
        raise HTTPException(status_code=422, detail="That is more than 1000 sessions. Choose fewer weeks or longer sessions.")
    rows = db.scalars(select(AvailabilitySlot).where(AvailabilitySlot.therapist_id == profile.id, AvailabilitySlot.ends_at > now)).all()
    withdrawn = {(r.starts_at, r.ends_at): r for r in rows if r.withdrawn_at is not None}
    busy = [(r.starts_at, r.ends_at) for r in rows if r.withdrawn_at is None] + busy_with_groups(db, user.id)
    added = 0
    for start, end in wanted:
        if any(s < end and e > start for s, e in busy):
            continue
        if (start, end) in withdrawn:
            withdrawn[(start, end)].withdrawn_at = None
        else:
            db.add(AvailabilitySlot(therapist_id=profile.id, starts_at=start, ends_at=end))
        added += 1
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Your calendar changed at the same moment. Please try again.") from exc
    return WeeklyOut(added=added, skipped=len(wanted) - added, days_off=len(away))


def _time_off(db: Session, user: User, since: date) -> Sequence[TherapistTimeOff]:
    return db.scalars(select(TherapistTimeOff).where(TherapistTimeOff.therapist_user_id == user.id, TherapistTimeOff.last_day >= since).order_by(TherapistTimeOff.first_day)).all()


@router.get("/therapists/me/availability/time-off", response_model=TimeOffList)
def list_time_off(db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> TimeOffList:
    return TimeOffList(items=[TimeOffItem(id=o.id, first_day=o.first_day, last_day=o.last_day) for o in _time_off(db, user, datetime.now(IST).date())])


@router.delete("/therapists/me/availability/time-off/{time_off_id}", response_model=TimeOffList)
def end_time_off(time_off_id: int, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> TimeOffList:
    """Weekly hours can be added on those days again. Slots that were taken off are not put back by themselves."""
    row = db.scalar(select(TherapistTimeOff).where(TherapistTimeOff.id == time_off_id, TherapistTimeOff.therapist_user_id == user.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Time off not found")
    db.delete(row)
    db.commit()
    return list_time_off(db, user)


@router.post("/therapists/me/availability/time-off", response_model=TimeOffOut)
def take_time_off(payload: TimeOffIn, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> TimeOffOut:
    profile = _my_profile(db, user)
    first = datetime.combine(payload.first_day, time(), tzinfo=IST)
    last = datetime.combine(payload.last_day + timedelta(days=1), time(), tzinfo=IST)
    inside = (AvailabilitySlot.therapist_id == profile.id, AvailabilitySlot.withdrawn_at.is_(None), AvailabilitySlot.starts_at >= max(first, datetime.now(timezone.utc)),
              AvailabilitySlot.starts_at < last)
    db.execute(select(AvailabilitySlot.id).where(*inside).with_for_update())  # wait for a booking that is being made, then see it
    free = db.scalars(select(AvailabilitySlot).where(*inside, ~slot_is_taken()).with_for_update()).all()
    booked = len(db.scalars(select(AvailabilitySlot.id).where(*inside, slot_is_taken())).all())
    for slot in free:
        slot.withdrawn_at = datetime.now(timezone.utc)
    if not any(o.first_day <= payload.first_day and o.last_day >= payload.last_day for o in _time_off(db, user, payload.first_day)):
        db.add(TherapistTimeOff(therapist_user_id=user.id, first_day=payload.first_day, last_day=payload.last_day))
    db.commit()
    return TimeOffOut(removed=len(free), booked=booked)


@router.get("/client/bookings", dependencies=[Depends(client_rate_limit)], response_model=ClientBookingsOut)
def my_bookings(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> ClientBookingsOut:
    with system_privileges(db):  # own rows only; a session stays listed after its practice stops being public
        rows = db.execute(select(Booking, AvailabilitySlot, TherapistProfile, User.name).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id)
                          .join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id).join(User, User.id == TherapistProfile.user_id)
                          .where(Booking.client_id == user.id).order_by(AvailabilitySlot.starts_at.desc()).limit(200)).all()
        now = datetime.now(timezone.utc)
        return ClientBookingsOut(items=[ClientBooking(
            id=b.id, status=b.status, starts_at=s.starts_at, ends_at=s.ends_at, therapist_id=t.id, therapist=name or "", past=s.ends_at <= now,
            can_change=b.status != CANCELLED and s.starts_at - now >= client_change_notice(),
            late_fee=late_fee(db, b, t) if b.status != CANCELLED and s.starts_at > now and is_late(s) else None) for b, s, t, name in rows])


@router.get("/bookings/{booking_id}/calendar", response_class=Response)
def calendar_file(booking_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client, UserRole.therapist))) -> Response:
    """An .ics file. It names nobody and does not say what the session is: shared calendars are often visible to family or colleagues."""
    booking, slot, _ = booking_for_participant(db, booking_id, user)

    def stamp(t: datetime) -> str:
        return t.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Saarthi//Sessions//EN", "METHOD:PUBLISH", "BEGIN:VEVENT", f"UID:session-{booking.id}@saarthi",
             f"DTSTAMP:{stamp(datetime.now(timezone.utc))}", f"DTSTART:{stamp(slot.starts_at)}", f"DTEND:{stamp(slot.ends_at)}", "SUMMARY:Saarthi session",
             "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:Saarthi session", "TRIGGER:-PT15M", "END:VALARM", "END:VEVENT", "END:VCALENDAR", ""]
    return Response("\r\n".join(lines), media_type="text/calendar", headers={"Content-Disposition": f'attachment; filename="saarthi-session-{booking.id}.ics"'})
