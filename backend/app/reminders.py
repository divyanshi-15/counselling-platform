"""Gentle reminders, sent by the worker (one `reminders.run` job a day). Off by default (a client opts in); every send is idempotent via
reminder_log.idempotency_key. Copy is short, kind, English or Hindi, never about streaks or missed days.
Email only; no client text is ever included."""
from __future__ import annotations

import os
import smtplib
from datetime import date, datetime, timezone
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app import outbox
from backend.app.db import SessionLocal
from backend.app.models import Assignment, MoodCheckin, ReminderLog, ReminderPreference, User

COPY = {
    "checkin": {
        "en": ("A quiet moment for you", "Whenever you have a minute today, you can note how you are feeling and how you slept. "
                                         "No pressure at all.\n\nTo stop these reminders, switch them off in My space > Reminders."),
        "hi": ("आपके लिए एक शांत पल", "आज जब भी समय मिले, आप बता सकते हैं कि आप कैसा महसूस कर रहे हैं और नींद कैसी रही। "
                                      "कोई दबाव नहीं है।\n\nये रिमाइंडर बंद करने के लिए: मेरा स्पेस > रिमाइंडर।"),
    },
    "nudge": {
        "en": ("An exercise is waiting for you", "Your therapist shared an exercise with you. Whenever it suits you, "
                                                  "you can open it from My space.\n\nTo stop these reminders, switch them off in My space > Reminders."),
        "hi": ("आपके लिए एक अभ्यास तैयार है", "आपके थेरेपिस्ट ने आपके साथ एक अभ्यास साझा किया है। जब भी आपको ठीक लगे, "
                                              "इसे मेरा स्पेस से खोल सकते हैं।\n\nये रिमाइंडर बंद करने के लिए: मेरा स्पेस > रिमाइंडर।"),
    },
}
NUDGE_AFTER_DAYS = 2
NUDGE_EVERY_DAYS = 3


def _reminder_final(ref_id: int, status: str) -> None:
    with SessionLocal() as db:
        log = db.get(ReminderLog, ref_id)
        if log is not None:
            log.status = outbox.email_status(status)
            db.commit()


outbox.ON_FINAL["reminder_log"] = _reminder_final


def _send_once(db: Session, client: User, kind: str, key: str) -> bool:
    """Claim the key and stage the email in one transaction, then send: a second run (or process) finds the key and
    does nothing, and a crash before sending leaves the email in the outbox for the relay."""
    log = ReminderLog(client_id=client.id, kind=kind, idempotency_key=key, status="pending")
    db.add(log)
    try:
        db.flush()
        subject, body = COPY[kind]["hi" if client.language == "hi" else "en"]
        event = outbox.add(db, "email", f"reminder:{key}", {"to": client.email, "subject": subject, "body": body},
                           ref_type="reminder_log", ref_id=log.id)
        db.commit()
    except IntegrityError:
        db.rollback()
        return False
    return outbox.dispatch(event.id) == "sent"


def run_reminders(db: Session, today: date | None = None) -> dict[str, int]:
    today = today or datetime.now(timezone.utc).date()
    sent = {"checkin": 0, "nudge": 0}
    prefs = db.scalars(select(ReminderPreference).where(
        (ReminderPreference.daily_checkin.is_(True)) | (ReminderPreference.exercise_nudges.is_(True)))).all()
    for pref in prefs:
        client = db.get(User, pref.client_id)
        if client is None or not client.is_active or client.role != "client":
            continue
        if pref.daily_checkin and db.scalar(select(MoodCheckin.id).where(
                MoodCheckin.client_id == client.id, MoodCheckin.entry_date == today)) is None:
            sent["checkin"] += _send_once(db, client, "checkin", f"checkin:{client.id}:{today.isoformat()}")
        if pref.exercise_nudges:
            waiting = db.scalars(select(Assignment).where(Assignment.client_id == client.id, Assignment.status == "assigned")
                                 .order_by(Assignment.created_at)).first()
            if waiting is not None and (today - waiting.created_at.date()).days >= NUDGE_AFTER_DAYS:
                bucket = today.toordinal() // NUDGE_EVERY_DAYS  # at most one nudge per client every few days
                sent["nudge"] += _send_once(db, client, "nudge", f"nudge:{client.id}:{bucket}")
    return sent
