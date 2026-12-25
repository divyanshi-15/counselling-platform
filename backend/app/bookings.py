"""Availability, bookings, intake and the client dashboard. A booking is cancelled, never deleted: its slot opens again
(or is withdrawn when the therapist cancels) and at most one live booking can hold a slot, enforced by a partial unique index."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app import outbox, packages, programmes
from backend.app.auth import get_current_user, get_optional_current_user, require_roles
from backend.app.billing import charge_late_cancellation, invoice_for_booking, late_fee, void_for_booking
from backend.app.clinical import raise_risk_alert, risk_alert_exists, scan_client_text, text_digest
from backend.app.db import get_db, system_privileges
from backend.app.exercises import approved_exercises, with_notice
from backend.app.models import (
    AccountDeletion,
    AuditLog,
    AvailabilitySlot,
    Booking,
    GroupMeeting,
    IntakeForm,
    IntakeResponse,
    Invoice,
    Practice,
    TherapistProfile,
    User,
    UserRole,
    WaitlistEntry,
)
from backend.app.notifications import notify_user
from backend.app.ratelimit import client_rate_limit
from backend.app.safety import crisis_message
from backend.app.schemas import (
    AvailabilityOut,
    AvailabilitySlotIn,
    BookingChangeOut,
    BookingIn,
    BookingOut,
    ClientDashboardOut,
    IntakeFormIn,
    IntakeFormOut,
    IntakeResponseIn,
    IntakeResponseOut,
    IntakeSubmitOut,
    MySlotOut,
    MySlotsOut,
    TherapistBookingsOut,
)

router = APIRouter(tags=["bookings"])


CANCELLED = "cancelled"


def slot_is_taken():
    """SQL condition: a live (not cancelled) booking holds this slot. Ask it with system privileges: a client's own view
    does not include other people's bookings."""
    return select(Booking.id).where(Booking.availability_slot_id == AvailabilitySlot.id, Booking.status != CANCELLED).exists()


def client_change_notice() -> timedelta:
    """How long before the start a client can still cancel or move a session themselves."""
    return timedelta(hours=float(os.getenv("CLIENT_CHANGE_NOTICE_HOURS", "12")))


def public_therapist_query(db: Session, therapist_id: int | None = None):
    query = (
        db.query(TherapistProfile, User, Practice)
        .join(User, User.id == TherapistProfile.user_id)
        .join(Practice, Practice.id == TherapistProfile.practice_id)
        .filter(
            TherapistProfile.verified.is_(True),
            TherapistProfile.left_practice_at.is_(None),
            ~select(AccountDeletion.user_id).where(AccountDeletion.user_id == TherapistProfile.user_id).exists(),  # leaving Saarthi: takes nobody new
            Practice.status == "published",
            Practice.verified.is_(True),
        )
    )
    if therapist_id is not None:
        query = query.filter(TherapistProfile.id == therapist_id)
    return query


def therapist_payload(profile: TherapistProfile, user: User, practice: Practice) -> dict[str, object]:
    return {
        "id": profile.id,
        "name": user.name,
        "bio": profile.bio,
        "approaches": profile.approaches,
        "languages": profile.languages,
        "fee": profile.fee,
        "credentials": profile.credentials,
        "years_experience": profile.years_experience,
        "rating": profile.rating,
        "review_count": profile.review_count,
        "specialisations": profile.specialisations,
        "practice": {"id": practice.id, "name": practice.name, "slug": practice.slug},
    }


def booking_for_participant(db: Session, booking_id: int, user: User) -> tuple[Booking, AvailabilitySlot, TherapistProfile]:
    booking = db.query(Booking).filter(Booking.id == booking_id).first()
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    with system_privileges(db):  # a client keeps their session even if the practice is later unlisted; access is decided just below
        slot = db.query(AvailabilitySlot).filter(AvailabilitySlot.id == booking.availability_slot_id).first()
    profile = db.query(TherapistProfile).filter(TherapistProfile.id == slot.therapist_id).first() if slot else None
    allowed = (
        user.role == UserRole.admin
        or (user.role == UserRole.client and booking.client_id == user.id)
        or (user.role == UserRole.therapist and profile is not None and profile.user_id == user.id)
    )
    if not allowed:
        raise HTTPException(status_code=403, detail="Access denied")
    if slot is None or profile is None:
        raise HTTPException(status_code=404, detail="Booking details not found")
    if booking.status == CANCELLED:
        raise HTTPException(status_code=409, detail="This session was cancelled")
    return booking, slot, profile


_IST = timezone(timedelta(hours=5, minutes=30))  # every listed practice is in India; the offset has no DST


def _stage_booking_confirmation(db: Session, booking: Booking, client: User, therapist: User, practice: Practice,
                                slot: AvailabilitySlot) -> list[int]:
    """Two emails, staged in the booking's transaction and sent through the outbox (TLS, timeout, retries). No clinical data."""
    when = session_time(slot)
    body = f"Practice: {practice.name}\nTherapist: {therapist.name or therapist.email}\nSession time: {when}\n"
    people = {"client": (client.email, "Your counselling session is confirmed"),
              "therapist": (therapist.email, "A client booked a session")}
    return [outbox.add(db, "email", f"booking:{booking.id}:{who}", {"to": to, "subject": subject, "body": body}).id
            for who, (to, subject) in people.items()]


@router.get("/therapists/me/availability", response_model=MySlotsOut)
def my_availability(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    profile = db.query(TherapistProfile).filter(TherapistProfile.user_id == current_user.id).first()
    if profile is None:
        raise HTTPException(status_code=404, detail="Therapist profile not found")
    booked = {b for (b,) in db.query(Booking.availability_slot_id).filter(Booking.status != CANCELLED).all()}
    rows = (db.query(AvailabilitySlot).filter(AvailabilitySlot.therapist_id == profile.id,
                                              AvailabilitySlot.withdrawn_at.is_(None),
                                              AvailabilitySlot.starts_at > datetime.now(timezone.utc))
            .order_by(AvailabilitySlot.starts_at.asc()).all())
    return {"items": [{"id": r.id, "starts_at": r.starts_at.isoformat(), "ends_at": r.ends_at.isoformat(),
                       "booked": r.id in booked} for r in rows]}


@router.get("/therapists/{therapist_id}/availability", response_model=AvailabilityOut)
def public_therapist_availability(
    therapist_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
) -> dict[str, object]:
    if current_user is not None and current_user.role == UserRole.practice_owner:
        raise HTTPException(status_code=403, detail="Access denied")
    if public_therapist_query(db, therapist_id).first() is None:
        raise HTTPException(status_code=404, detail="Therapist not found")
    # Row-level security hides other clients' bookings from this viewer, so "is it taken?" is asked as trusted code.
    # Only slot times leave this block, never who booked them.
    with system_privileges(db):
        slots = (
            db.query(AvailabilitySlot)
            .filter(
                AvailabilitySlot.therapist_id == therapist_id,
                AvailabilitySlot.starts_at > datetime.now(timezone.utc),
                AvailabilitySlot.withdrawn_at.is_(None),
                ~slot_is_taken(),
            )
            .order_by(AvailabilitySlot.starts_at.asc())
            .all()
        )
    return {"items": [{"id": slot.id, "starts_at": slot.starts_at.isoformat(), "ends_at": slot.ends_at.isoformat()} for slot in slots]}


@router.delete("/therapists/me/availability/{slot_id}", status_code=204, response_class=Response)
def delete_availability_slot(
    slot_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> Response:
    slot = db.query(AvailabilitySlot).filter(AvailabilitySlot.id == slot_id).with_for_update().first()
    if slot is None:
        raise HTTPException(status_code=404, detail="Availability slot not found")
    profile = db.query(TherapistProfile).filter(TherapistProfile.user_id == current_user.id).first()
    if profile is None or slot.therapist_id != profile.id:
        raise HTTPException(status_code=403, detail="Access denied")
    statuses = {s for (s,) in db.query(Booking.status).filter(Booking.availability_slot_id == slot.id)}
    if statuses - {CANCELLED}:
        raise HTTPException(status_code=409, detail="This slot is booked and cannot be removed")
    if statuses:  # keep the row so the cancelled booking keeps its history
        slot.withdrawn_at = datetime.now(timezone.utc)
    else:
        db.delete(slot)
    db.commit()
    return Response(status_code=204)


@router.post("/therapists/me/availability", response_model=MySlotOut)
def create_availability_slot(
    payload: AvailabilitySlotIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    profile = db.query(TherapistProfile).filter(TherapistProfile.user_id == current_user.id).first()
    if profile is None:
        raise HTTPException(status_code=404, detail="Therapist profile not found")
    if payload.starts_at.tzinfo is None or payload.ends_at.tzinfo is None:
        raise HTTPException(status_code=422, detail="Availability times must include a timezone")
    if payload.starts_at <= datetime.now(timezone.utc) or payload.ends_at <= payload.starts_at:
        raise HTTPException(status_code=422, detail="Availability must be a future, positive-duration slot")
    if db.scalar(select(GroupMeeting.id).where(GroupMeeting.therapist_user_id == current_user.id, GroupMeeting.cancelled_at.is_(None),
                                               GroupMeeting.starts_at < payload.ends_at, GroupMeeting.ends_at > payload.starts_at).limit(1)) is not None:
        raise HTTPException(status_code=409, detail="A group of yours meets at this time")
    db.execute(select(TherapistProfile.id).where(TherapistProfile.id == profile.id).with_for_update())  # one change to a calendar at a time
    clash = db.scalars(select(AvailabilitySlot).where(AvailabilitySlot.therapist_id == profile.id, AvailabilitySlot.withdrawn_at.is_(None),
                                                      AvailabilitySlot.starts_at < payload.ends_at, AvailabilitySlot.ends_at > payload.starts_at)).first()
    if clash is not None:
        same = (clash.starts_at, clash.ends_at) == (payload.starts_at, payload.ends_at)
        raise HTTPException(status_code=409, detail="Availability slot already exists" if same else "This overlaps another slot in your calendar")
    slot = (db.query(AvailabilitySlot).filter(AvailabilitySlot.therapist_id == profile.id, AvailabilitySlot.starts_at == payload.starts_at,
                                              AvailabilitySlot.ends_at == payload.ends_at, AvailabilitySlot.withdrawn_at.is_not(None)).first())
    if slot is not None:
        slot.withdrawn_at = None  # offering a withdrawn time again
    else:
        slot = AvailabilitySlot(therapist_id=profile.id, starts_at=payload.starts_at, ends_at=payload.ends_at)
        db.add(slot)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Availability slot already exists") from exc
    db.refresh(slot)
    return {"id": slot.id, "therapist_id": profile.id, "starts_at": slot.starts_at.isoformat(), "ends_at": slot.ends_at.isoformat(), "booked": False}


@router.get("/therapists/me/bookings", response_model=TherapistBookingsOut)
def therapist_bookings(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    profile = db.query(TherapistProfile).filter(TherapistProfile.user_id == current_user.id).first()
    if profile is None:
        raise HTTPException(status_code=404, detail="Therapist profile not found")
    rows = (
        db.query(Booking, AvailabilitySlot, User)
        .join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id)
        .join(User, User.id == Booking.client_id)
        .filter(AvailabilitySlot.therapist_id == profile.id)
        .order_by(AvailabilitySlot.starts_at.asc())
        .all()
    )
    return {"items": [{"id": booking.id, "status": booking.status,
                       "starts_at": slot.starts_at.isoformat(), "ends_at": slot.ends_at.isoformat(),
                       "client": {"id": client.id, "name": client.name}}
                      for booking, slot, client in rows]}


def _bookable_slot(db: Session, slot_id: int):
    slot = db.query(AvailabilitySlot).filter(AvailabilitySlot.id == slot_id).first()
    if slot is not None:
        with system_privileges(db):  # one booking or time off at a time; clients may not lock calendar rows themselves
            slot = db.scalar(select(AvailabilitySlot).where(AvailabilitySlot.id == slot_id).with_for_update().execution_options(populate_existing=True))
    if slot is None:
        raise HTTPException(status_code=404, detail="Availability slot not found")
    public_row = public_therapist_query(db, slot.therapist_id).first()
    if public_row is None:
        raise HTTPException(status_code=404, detail="Therapist not found")
    if slot.starts_at <= datetime.now(timezone.utc) or slot.withdrawn_at is not None:
        raise HTTPException(status_code=409, detail="Availability slot is no longer bookable")
    with system_privileges(db):
        taken = db.scalar(select(Booking.id).where(Booking.availability_slot_id == slot.id, Booking.status != CANCELLED)) is not None
    if taken:
        raise HTTPException(status_code=409, detail="Availability slot is already booked")
    return slot, public_row


@router.post("/bookings", dependencies=[Depends(client_rate_limit)], response_model=BookingOut)
def create_booking(
    payload: BookingIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.client)),
) -> dict[str, object]:
    slot, public_row = _bookable_slot(db, payload.availability_slot_id)
    profile, therapist, practice = public_row
    booking = Booking(client_id=current_user.id, availability_slot_id=slot.id, status="confirmed")
    db.add(booking)
    try:
        db.flush()
        events = _stage_booking_confirmation(db, booking, current_user, therapist, practice, slot)
        notify_user(db, therapist.id, "session_booked", "/therapist/bookings")
        if not programmes.use_one(db, booking, profile, slot.starts_at) and not packages.use_one(db, booking, therapist.id, slot.starts_at):
            invoice_for_booking(db, booking, profile, slot.starts_at)
        db.execute(delete(WaitlistEntry).where(WaitlistEntry.client_id == current_user.id, WaitlistEntry.therapist_user_id == therapist.id))  # the wait is over
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Availability slot is already booked") from exc
    sent = [outbox.email_status(outbox.dispatch(event_id)) for event_id in events]
    email_status = next((s for s in ("failed", "not_configured") if s in sent), "sent")
    return {"id": booking.id, "status": booking.status, "therapist_id": profile.id,
            "starts_at": slot.starts_at.isoformat(), "ends_at": slot.ends_at.isoformat(),
            "confirmation_email": email_status}


def notify_change(db: Session, booking: Booking, profile: TherapistProfile, subject: str, line: str, *, kind: str, actor_id: int) -> list[int]:
    """Tell both people. No clinical content, and no reason: that is between the client and the therapist."""
    client, therapist = db.get(User, booking.client_id), db.get(User, profile.user_id)
    body = f"{line}\n\nYou can see your sessions in Saarthi.\n"
    for person, link in ((client, "/client/sessions"), (therapist, "/therapist/bookings")):
        if person is not None and person.id != actor_id:
            notify_user(db, person.id, kind, link)
    batch = uuid4().hex  # a booking can move more than once, so each change is its own message
    return [outbox.add(db, "email", f"booking:{booking.id}:{batch}:{who}", {"to": person.email, "subject": subject, "body": body}).id
            for who, person in (("client", client), ("therapist", therapist)) if person is not None]


def _lock_booking(db: Session, booking_id: int) -> Booking | None:
    """One change to a booking at a time, and always decided on how it is now, not on how it was before the wait."""
    return db.scalar(select(Booking).where(Booking.id == booking_id).with_for_update().execution_options(populate_existing=True))


def _changeable_booking(db: Session, booking_id: int, user: User, *, late_ok: bool = False) -> tuple[Booking, AvailabilitySlot, TherapistProfile]:
    _lock_booking(db, booking_id)
    booking, slot, profile = booking_for_participant(db, booking_id, user)
    now = datetime.now(timezone.utc)
    if slot.starts_at <= now:
        raise HTTPException(status_code=409, detail="This session has already started")
    if user.role == UserRole.client and not late_ok and is_late(slot):
        hours = f"{client_change_notice().total_seconds() / 3600:g}"
        raise HTTPException(status_code=409, detail=f"Sessions can be changed up to {hours} hours before they start. Please contact your practice.")
    return booking, slot, profile


def is_late(slot: AvailabilitySlot) -> bool:
    return slot.starts_at - datetime.now(timezone.utc) < client_change_notice()


def session_time(slot: AvailabilitySlot) -> str:
    return slot.starts_at.astimezone(_IST).strftime("%A %d %B %Y, %I:%M %p IST")


@router.post("/bookings/{booking_id}/cancel", dependencies=[Depends(client_rate_limit)], response_model=BookingChangeOut)
def cancel_booking(booking_id: int, accept_fee: bool = False, db: Session = Depends(get_db),
                   current_user: User = Depends(require_roles(UserRole.client, UserRole.therapist))) -> dict[str, object]:
    """Repeating a cancel is harmless. When a client cancels, the time opens for others; when the therapist does, it is withdrawn."""
    existing = _lock_booking(db, booking_id)
    if existing is not None and existing.status == CANCELLED and existing.cancelled_by == current_user.id:
        with system_privileges(db):
            slot = db.get_one(AvailabilitySlot, existing.availability_slot_id)
        return {"id": existing.id, "status": CANCELLED, "starts_at": slot.starts_at.isoformat(), "ends_at": slot.ends_at.isoformat()}
    booking, slot, profile = _changeable_booking(db, booking_id, current_user, late_ok=True)
    late = current_user.role == UserRole.client and is_late(slot)
    if late and (not accept_fee or late_fee(db, booking, profile) is None):
        _changeable_booking(db, booking_id, current_user)  # says how long before the start this is possible
    now = datetime.now(timezone.utc)
    booking.status, booking.cancelled_at, booking.cancelled_by = CANCELLED, now, current_user.id
    if current_user.role == UserRole.therapist:
        slot.withdrawn_at = now
    if late:  # what the client accepted: a fee, or the session from their package
        charge_late_cancellation(db, booking, profile)
    else:
        void_for_booking(db, booking.id)
        packages.give_back(db, booking)
    db.add(AuditLog(action="booking.cancel", actor_id=current_user.id, entity_type="booking", entity_id=booking.id,
                    details={"by": str(current_user.role), "late": late}))
    events = notify_change(db, booking, profile, "A counselling session was cancelled", f"The session on {session_time(slot)} was cancelled.",
                           kind="session_cancelled", actor_id=current_user.id)
    db.commit()
    for event_id in events:
        outbox.dispatch(event_id)
    return {"id": booking.id, "status": booking.status, "starts_at": slot.starts_at.isoformat(), "ends_at": slot.ends_at.isoformat()}


@router.post("/bookings/{booking_id}/reschedule", dependencies=[Depends(client_rate_limit)], response_model=BookingChangeOut)
def reschedule_booking(booking_id: int, payload: BookingIn, db: Session = Depends(get_db),
                       current_user: User = Depends(require_roles(UserRole.client))) -> dict[str, object]:
    """Move to another open time with the same therapist. The booking keeps its intake answers and its room."""
    booking, old, profile = _changeable_booking(db, booking_id, current_user)
    if payload.availability_slot_id != old.id:
        slot, _ = _bookable_slot(db, payload.availability_slot_id)
        if slot.therapist_id != profile.id:
            raise HTTPException(status_code=422, detail="Choose a time with the same therapist")
        if not packages.covers(db, booking, slot.starts_at):
            raise HTTPException(status_code=409, detail="This session is paid for by a package or programme that has ended by then. Please choose an earlier time.")
        booking.availability_slot_id = slot.id
        with system_privileges(db):
            db.execute(update(Invoice).where(Invoice.booking_id == booking.id, Invoice.status == "due").values(due_on=slot.starts_at.astimezone(_IST).date()))
        db.add(AuditLog(action="booking.reschedule", actor_id=current_user.id, entity_type="booking", entity_id=booking.id,
                        details={"from_slot": old.id, "to_slot": slot.id}))
        events = []
        try:
            db.flush()
            events = notify_change(db, booking, profile, "A counselling session was moved",
                                   f"The session on {session_time(old)} was moved to {session_time(slot)}.", kind="session_changed", actor_id=current_user.id)
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(status_code=409, detail="Availability slot is already booked") from exc
        for event_id in events:
            outbox.dispatch(event_id)
    else:
        slot = old
    return {"id": booking.id, "status": booking.status, "starts_at": slot.starts_at.isoformat(), "ends_at": slot.ends_at.isoformat()}


@router.put("/therapists/me/intake-form")
def save_intake_form(
    payload: IntakeFormIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    field_ids: set[str] = set()
    for field in payload.fields:
        field_id = field.get("id")
        label = field.get("label")
        if not isinstance(field_id, str) or not field_id or not isinstance(label, str) or not label.strip():
            raise HTTPException(status_code=422, detail="Each intake field needs a non-empty id and label")
        if field_id in field_ids:
            raise HTTPException(status_code=422, detail="Intake field ids must be unique")
        field_ids.add(field_id)

    profile = db.query(TherapistProfile).filter(TherapistProfile.user_id == current_user.id).first()
    if profile is None:
        raise HTTPException(status_code=404, detail="Therapist profile not found")
    form = db.query(IntakeForm).filter(IntakeForm.therapist_id == profile.id).first()
    if form is None:
        form = IntakeForm(therapist_id=profile.id, fields_json=payload.fields)
        db.add(form)
    else:
        form.fields_json = payload.fields
        form.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(form)
    return {"id": form.id, "therapist_id": profile.id, "fields": form.fields_json}


# Used until a therapist writes their own questions, so the first client of a new therapist never meets an error.
FIRST_QUESTIONS = {
    "en": [("goals", "What would you like help with?", True), ("history", "Have you had counselling before? What helped, and what did not?", False),
           ("anything_else", "Is there anything else your therapist should know before you meet?", False)],
    "hi": [("goals", "आप किस बात में मदद चाहते हैं?", True), ("history", "क्या आपने पहले काउंसलिंग ली है? किससे मदद मिली, किससे नहीं?", False),
           ("anything_else", "मिलने से पहले आपके थेरेपिस्ट को और क्या पता होना चाहिए?", False)],
}


def _intake_form(db: Session, profile: TherapistProfile, language: str | None = "en") -> IntakeForm:
    with system_privileges(db):  # the caller was already checked as a participant in this booking
        form = db.query(IntakeForm).filter(IntakeForm.therapist_id == profile.id).first()
    if form is None:
        questions = FIRST_QUESTIONS["hi" if language == "hi" else "en"]
        return IntakeForm(therapist_id=profile.id, fields_json=[{"id": i, "label": label, "required": needed} for i, label, needed in questions])
    return form


@router.get("/bookings/{booking_id}/intake-form", response_model=IntakeFormOut)
def get_booking_intake_form(
    booking_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    booking, _, profile = booking_for_participant(db, booking_id, current_user)
    form = _intake_form(db, profile, current_user.language)
    return {"booking_id": booking.id, "fields": form.fields_json}


@router.post("/bookings/{booking_id}/intake-response", dependencies=[Depends(client_rate_limit)],
          response_model=IntakeSubmitOut)
def submit_booking_intake_response(
    booking_id: int,
    payload: IntakeResponseIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.client)),
) -> dict[str, object]:
    booking, _, profile = booking_for_participant(db, booking_id, current_user)
    form = _intake_form(db, profile)
    submitted = db.query(IntakeResponse).filter(IntakeResponse.booking_id == booking.id).first() is not None
    risk = scan_client_text(payload.answers)  # before validation: an incomplete form must not swallow a crisis
    fields = {field["id"]: field for field in form.fields_json}
    unknown_answers = set(payload.answers) - set(fields)
    missing_answers = {field_id for field_id, field in fields.items() if field.get("required", False)} - set(payload.answers)
    if risk and (submitted or unknown_answers or missing_answers):  # cannot be saved, but still stops and alerts
        digest = text_digest(risk["text"])
        key = f"risk:intake:{booking.id}:{digest}"
        if not risk_alert_exists(db, key):
            raise_risk_alert(db, therapist_user_id=profile.user_id, client_id=current_user.id, source="intake_response",
                             source_id=None, match=risk["match"], text=risk["text"], dedupe_key=key)
            db.commit()
        return with_notice({"id": None, "booking_id": booking.id, "answers": payload.answers, "submitted_at": None,
                            "safety": {"flagged": True, "message": crisis_message(current_user.language)}})
    if unknown_answers or missing_answers:
        raise HTTPException(status_code=422, detail="Answers must match the intake form fields")
    if submitted:
        raise HTTPException(status_code=409, detail="Intake response already submitted")
    response = IntakeResponse(booking_id=booking.id, client_id=current_user.id, answers_json=payload.answers)
    db.add(response)
    if risk:
        db.flush()
        raise_risk_alert(db, therapist_user_id=profile.user_id, client_id=current_user.id,
                         source="intake_response", source_id=response.id, match=risk["match"], text=risk["text"])
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Intake response already submitted") from exc
    db.refresh(response)
    return with_notice({"id": response.id, "booking_id": response.booking_id, "answers": response.answers_json,
                        "submitted_at": response.submitted_at.isoformat(),
                        "safety": {"flagged": bool(risk), "message": crisis_message(current_user.language) if risk else None}})


@router.get("/bookings/{booking_id}/intake-response", response_model=IntakeResponseOut)
def get_booking_intake_response(
    booking_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    booking, _, _ = booking_for_participant(db, booking_id, current_user)
    response = db.query(IntakeResponse).filter(IntakeResponse.booking_id == booking.id).first()
    if response is None:
        raise HTTPException(status_code=404, detail="Intake response not found")
    return {"id": response.id, "booking_id": response.booking_id, "client_id": response.client_id,
            "answers": response.answers_json, "submitted_at": response.submitted_at.isoformat()}


@router.get("/client/dashboard", dependencies=[Depends(client_rate_limit)], response_model=ClientDashboardOut)
def client_dashboard(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.client)),
) -> dict[str, object]:
    with system_privileges(db):  # own bookings only; slots of an unlisted practice are otherwise hidden from its clients
        rows = (
            db.query(Booking, AvailabilitySlot, TherapistProfile, User, Practice)
            .join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id)
            .join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id)
            .join(User, User.id == TherapistProfile.user_id)
            .join(Practice, Practice.id == TherapistProfile.practice_id)
            .filter(Booking.client_id == current_user.id, Booking.status != CANCELLED)
            .order_by(AvailabilitySlot.starts_at.asc())
            .all()
        )
    now = datetime.now(timezone.utc)
    # until it ends, not until it starts: the client still needs the join link five minutes in
    upcoming = next((row for row in rows if row[0].status == "confirmed" and row[1].ends_at >= now), None)
    selected = upcoming or (rows[-1] if rows else None)
    if selected is None:
        return with_notice({"practice": None, "therapist": None, "upcoming_session": None,
                            "approved_exercises": approved_exercises(db, current_user.id)})
    booking, slot, profile, therapist_user, practice = selected
    return with_notice({
        "practice": {"id": practice.id, "name": practice.name, "slug": practice.slug},
        "therapist": therapist_payload(profile, therapist_user, practice),
        "upcoming_session": ({"id": booking.id, "starts_at": slot.starts_at.isoformat(),
                              "ends_at": slot.ends_at.isoformat(), "status": booking.status,
                              "can_change": not is_late(slot),
                              "late_fee": late_fee(db, booking, profile) if slot.starts_at > now and is_late(slot) else None} if upcoming else None),
        "approved_exercises": approved_exercises(db, current_user.id),
    })
