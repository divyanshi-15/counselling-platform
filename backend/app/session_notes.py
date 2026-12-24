"""Saving a therapist's session notes: used when they type notes and when they accept a draft from the note-taker."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.app import jobs
from backend.app.bookings import booking_for_participant
from backend.app.clinical import raise_risk_alert, scan_client_text
from backend.app.models import Booking, TherapistProfile, TherapySession, User, UserRole


def therapist_booking(db: Session, booking_id: int, user: User) -> tuple[Booking, TherapistProfile]:
    if user.role != UserRole.therapist:
        raise HTTPException(status_code=403, detail="Access denied")
    booking, _, profile = booking_for_participant(db, booking_id, user)
    return booking, profile


def session_payload(row: TherapySession) -> dict[str, Any]:
    return {"id": row.id, "booking_id": row.booking_id, "client_id": row.client_id, "source": row.note_source,
            "raw_notes": row.raw_notes, "structured": row.structured_json, "structured_status": row.structured_status,
            "risk_flag": row.risk_flag, "updated_at": row.updated_at.isoformat()}


def save_notes(db: Session, booking: Booking, profile: TherapistProfile, user: User, raw_notes: str, source: str) -> dict[str, Any]:
    row = db.query(TherapySession).filter(TherapySession.booking_id == booking.id).first()
    if row is None:
        row = TherapySession(booking_id=booking.id, client_id=booking.client_id, therapist_user_id=user.id)
    row.raw_notes = raw_notes
    row.note_source = source
    row.structured_json = None  # any AI structuring is stale once notes change
    row.structured_status = "none"
    row.updated_at = datetime.now(timezone.utc)
    risk = scan_client_text(raw_notes)  # transcripts contain client speech
    row.risk_flag = bool(risk)
    db.add(row)
    db.flush()
    if risk:
        raise_risk_alert(db, therapist_user_id=user.id, client_id=booking.client_id,
                         source="session_notes", source_id=row.id, match=risk["match"], text=risk["text"])
    db.commit()
    # Embedding is slow, so it runs as a job after the notes are saved. The job re-reads the notes, so the latest always win.
    jobs.enqueue("rag.index_session", {"session_id": row.id}, practice_id=profile.practice_id, user_id=user.id,
                 idempotency_key=f"rag-index:{row.id}:{hashlib.sha256(raw_notes.encode()).hexdigest()[:24]}")
    return session_payload(row) | {"safety": {"flagged": bool(risk), "message": risk["message"] if risk else None}}
