"""Deterministic clinical helpers shared by endpoints and agents. No LLM calls here."""
from __future__ import annotations

import hashlib
import re
from contextvars import ContextVar
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.db import system_privileges
from backend.app.instruments import INSTRUMENTS
from backend.app.models import Alert, AvailabilitySlot, Booking, CasePlan, MoodCheckin, TherapistProfile, User
from backend.app.notifications import notify_user
from backend.app.safety import free_text_values, risk_check, risk_scan

# One list per request, shared with the worker threads that handle it: filled when a client's words are a crisis, so the
# fixed message is still sent if anything after the scan fails (a full disk, a database that is down). See request_guard.py.
crisis_heard: ContextVar[list[bool] | None] = ContextVar("crisis_heard", default=None)


def scan_client_text(value: object) -> dict | None:
    """Run the safety layer over every free-text string in value. Returns the first hit, else None."""
    for text in free_text_values(value):
        result = risk_scan(text)
        if result["flagged"]:
            if (heard := crisis_heard.get()) is not None:
                heard.append(True)
            return result | {"text": text}
    return None


_NO = re.compile(r"\W*(?:no|none|never|not at all|nope|na|n/a|nahi+n?|nahin?|kabhi nahi+n?|नहीं|कभी नहीं|बिल्कुल नहीं)\W*", re.IGNORECASE)


def risk_question(fields: list[dict], answers: dict[str, object]) -> dict | None:
    """A question that itself asks about self-harm, answered with anything but a plain no. "Yes" alone says nothing to the scan."""
    for field in fields:
        answer = str(answers.get(field["id"]) or "").strip()
        if answer and not _NO.fullmatch(answer) and risk_check(field["label"])["flagged"]:
            if (heard := crisis_heard.get()) is not None:
                heard.append(True)
            return {"flagged": True, "match": "answer to a question about self-harm", "text": f"{field['label']} {answer}"}
    return None


def text_digest(text: str) -> str:
    return hashlib.sha256(text.encode(errors="replace")).hexdigest()[:16]


def current_therapists(db: Session, client_id: int) -> list[tuple[int, int | None]]:
    """(therapist user id, practice id), the one the client started with most recently first: by live booking or case plan,
    so somebody who changed therapist is not still matched to the old one. Closed accounts are left out. Ids only, so it
    reads past the client's own row-level view (a client cannot see their case plan)."""
    with system_privileges(db):
        started: dict[int, datetime] = {}
        booked = select(TherapistProfile.user_id, Booking.created_at).join(AvailabilitySlot, AvailabilitySlot.therapist_id == TherapistProfile.id).join(
            Booking, Booking.availability_slot_id == AvailabilitySlot.id).where(Booking.client_id == client_id, Booking.status != "cancelled")
        planned = select(CasePlan.therapist_user_id, CasePlan.created_at).where(CasePlan.client_id == client_id)
        for therapist, at in [*db.execute(booked), *db.execute(planned)]:
            if therapist not in started or at > started[therapist]:
                started[therapist] = at
        profiles = {p.user_id: p.practice_id for p in db.scalars(select(TherapistProfile).join(User, User.id == TherapistProfile.user_id).where(
            TherapistProfile.user_id.in_(started), User.is_active.is_(True)))}
        return [(t, profiles[t]) for t in sorted(started, key=lambda t: started[t], reverse=True) if t in profiles]


def raise_risk_alert(db: Session, *, therapist_user_id: int, client_id: int, source: str,
                     source_id: int | None, match: str | None, text: str | None = None, dedupe_key: str | None = None) -> Alert:
    # payload["text"] (the triggering words) is shown only to the assigned therapist via /therapists/me/alerts;
    # it must never be logged or put into emails/notifications.
    payload = {"source": source, "source_id": source_id, "match": match}
    if text:
        payload["text"] = text
    alert = Alert(therapist_user_id=therapist_user_id, client_id=client_id, type="risk", priority="high", payload=payload,
                  dedupe_key=dedupe_key)
    with system_privileges(db):  # a client's words raise a record only their therapist may read
        db.add(alert)
        notify_user(db, therapist_user_id, "risk_alert", "/therapist")  # says only that an alert is waiting
        db.flush()
    return alert


def risk_alert_exists(db: Session, dedupe_key: str) -> bool:
    """An alert for the same words is still waiting. Once the therapist has acknowledged it, the same words raise a new one."""
    with system_privileges(db):
        return db.scalar(select(Alert.id).where(Alert.dedupe_key == dedupe_key, Alert.acknowledged.is_(False))) is not None


def assessment_total(kind: str, item_scores: list[int]) -> int:
    test = INSTRUMENTS.get(kind)
    if test is None:
        raise ValueError(f"type must be one of {', '.join(INSTRUMENTS)}")
    low, high = test.options[0][0], test.options[-1][0]
    if len(item_scores) != len(test.items) or any(not isinstance(s, int) or not low <= s <= high for s in item_scores):
        raise ValueError(f"{kind} needs {len(test.items)} item scores, each {low}-{high}")
    return sum(item_scores)


def phq9_item9_positive(kind: str, item_scores: list[int]) -> bool:
    return kind == "PHQ9" and len(item_scores) == 9 and item_scores[8] > 0


def mood_trend(db: Session, client_id: int, days: int = 14, today: date | None = None) -> dict:
    """Plain numbers only (mood 1-5, sleep hours): no interpretation. The free-text note is never included."""
    end = today or date.today()
    rows = db.scalars(select(MoodCheckin).where(MoodCheckin.client_id == client_id,
                                                MoodCheckin.entry_date > end - timedelta(days=days),
                                                MoodCheckin.entry_date <= end + timedelta(days=1))
                      .order_by(MoodCheckin.entry_date.asc())).all()
    n = len(rows)
    return {"days": days, "count": n,
            "avg_mood": round(sum(r.mood for r in rows) / n, 1) if n else None,
            "avg_sleep": round(sum(r.sleep_hours for r in rows) / n, 1) if n else None,
            "entries": [{"date": r.entry_date.isoformat(), "mood": r.mood, "sleep_hours": r.sleep_hours} for r in rows]}
