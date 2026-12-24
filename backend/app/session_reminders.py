"""Reminders for sessions and unpaid invoices. The worker runs `session_reminders` every five minutes and `invoice_reminders`
once a day. Each reminder is claimed in reminder_log in the same transaction that stages its messages, so it goes out once
however often this runs. Messages say when, never what or with whom."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app import outbox
from backend.app.bookings import CANCELLED
from backend.app.models import AvailabilitySlot, Booking, Invoice, ReminderLog, TherapistProfile, User
from backend.app.notifications import notify_user
from backend.app.reach import preference

IST = timezone(timedelta(hours=5, minutes=30))
DAY, HOUR = timedelta(hours=24), timedelta(hours=1)
TEXT: dict[str, dict[str, Any]] = {
    "day": {"en": ("Your appointment is coming up", "This is a reminder of your appointment on {when}.\n\nTo join, move or cancel it, log in to Saarthi and open My sessions.\n"
                                                    "You can turn these reminders off on your account page.\n"),
            "hi": ("आपका अपॉइंटमेंट आने वाला है", "यह {when} के आपके अपॉइंटमेंट की याद दिलाने के लिए है।\n\nजुड़ने, बदलने या रद्द करने के लिए सारथी में लॉग इन करें और 'मेरे सत्र' खोलें।\n"
                                              "आप ये रिमाइंडर अपने खाते के पेज पर बंद कर सकते हैं।\n")},
    "sms": {"en": "Reminder: your Saarthi appointment is on {when}.", "hi": "याद दिलाने के लिए: आपका सारथी अपॉइंटमेंट {when} को है।"},
    "invoice": {"en": ("An invoice is waiting", "You have an unpaid invoice in Saarthi. Log in and open Payments to see it.\nIf you have already paid, you can ignore this.\n"),
                "hi": ("एक इनवॉइस बाकी है", "सारथी में आपका एक इनवॉइस बाकी है। देखने के लिए लॉग इन करें और भुगतान खोलें।\nअगर आप भुगतान कर चुके हैं, तो इसे अनदेखा करें।\n")},
}


@dataclass(frozen=True)
class Appointment:
    key: str  # changes when the time does, so a moved session is reminded about again
    starts_at: datetime
    booked_at: datetime
    clients: tuple[int, ...]
    therapist: int
    client_link: str
    therapist_link: str


def _lang(user: User) -> str:
    return "hi" if user.language == "hi" else "en"


def _claim(db: Session, user_id: int, kind: str, key: str) -> bool:
    try:
        with db.begin_nested():
            db.add(ReminderLog(client_id=user_id, kind=kind, idempotency_key=key, status="sent"))
        return True
    except IntegrityError:
        return False


def _sessions(db: Session, now: datetime) -> Iterator[Appointment]:
    for booking, slot, therapist in db.execute(
            select(Booking, AvailabilitySlot, TherapistProfile.user_id).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id)
            .join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id)
            .where(Booking.status != CANCELLED, AvailabilitySlot.starts_at > now, AvailabilitySlot.starts_at <= now + DAY)):
        yield Appointment(f"booking:{booking.id}:{slot.id}", slot.starts_at, booking.created_at, (booking.client_id,), therapist, "/client/sessions", "/therapist/bookings")


SOURCES = [_sessions]


def session_reminders(db: Session, now: datetime | None = None) -> dict[str, int]:
    """A day before: email, text and WhatsApp as the client chose. An hour before: a notification for both people."""
    now, done = now or datetime.now(timezone.utc), {"day": 0, "hour": 0}
    for a in [x for source in SOURCES for x in source(db, now)]:
        left = a.starts_at - now
        if left <= HOUR:
            for person, link in [*((c, a.client_link) for c in a.clients), (a.therapist, a.therapist_link)]:
                if _claim(db, person, "session_hour", f"hour:{a.key}:{person}"):
                    notify_user(db, person, "session_soon", link)
                    done["hour"] += 1
        elif a.booked_at < a.starts_at - DAY:  # someone who booked this afternoon for this evening already knows
            for client_id in a.clients:
                if _claim(db, client_id, "session_day", f"day:{a.key}:{client_id}"):
                    done["day"] += _tell(db, db.get_one(User, client_id), a)
        db.commit()
    return done


def _tell(db: Session, user: User, a: Appointment) -> int:
    if not user.is_active:
        return 0
    pref, lang, key = preference(db, user.id), _lang(user), f"day:{a.key}:{user.id}"
    when = a.starts_at.astimezone(IST).strftime("%d %b, %I:%M %p IST")
    if pref is None or pref.session_email:
        subject, body = TEXT["day"][lang]
        outbox.add(db, "email", f"{key}:email", {"to": user.email, "subject": subject, "body": body.format(when=when)})
    if pref is not None and pref.session_sms:
        outbox.add(db, "sms", f"{key}:sms", {"user_id": user.id, "body": TEXT["sms"][lang].format(when=when)}, max_tries=3)
    if pref is not None and pref.session_whatsapp:
        outbox.add(db, "whatsapp", f"{key}:whatsapp", {"user_id": user.id, "when": when}, max_tries=3)
    return 1


def invoice_reminders(db: Session, today: date | None = None) -> int:
    """One reminder, the day after an invoice was due. Never a second one: chasing is for the practice to decide."""
    today, sent = today or datetime.now(IST).date(), 0
    for inv in db.scalars(select(Invoice).where(Invoice.status == "due", Invoice.due_on < today, Invoice.due_on >= today - timedelta(days=7))).all():
        user = db.get_one(User, inv.client_id)
        if user.is_active and _claim(db, user.id, "invoice", f"invoice:{inv.id}"):
            notify_user(db, user.id, "invoice_due", f"/client/invoices/{inv.id}")
            pref = preference(db, user.id)
            if pref is None or pref.session_email:
                subject, body = TEXT["invoice"][_lang(user)]
                outbox.add(db, "email", f"invoice-due:{inv.id}", {"to": user.email, "subject": subject, "body": body})
            sent += 1
        db.commit()
    return sent
