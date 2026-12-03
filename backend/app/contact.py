"""Public contact form. Every message is saved first; email delivery is best effort and never shown to the visitor.
Safety runs before anything else, with no model call."""
from __future__ import annotations

import logging
import os
import re
import smtplib
from datetime import datetime
from email.message import EmailMessage
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app import outbox
from backend.app.auth import require_roles
from backend.app.clinical import scan_client_text
from backend.app.db import SessionLocal, get_db
from backend.app.models import ContactMessage, UserRole
from backend.app.ratelimit import rate_limit, within_limit
from backend.app.safety import crisis_message

log = logging.getLogger(__name__)
router = APIRouter(tags=["contact"])
contact_form_limit = rate_limit("contact_form", "RATE_LIMIT_CONTACT_PER_HOUR", 5, window_seconds=3600)
# Crisis text is never refused: it gets the fixed message even over the normal limit. This higher cap only stops a flood
# of fake crisis messages from filling the admin queue; past it the fixed message is still shown but nothing is saved.
contact_crisis_limit = rate_limit("contact_crisis", "RATE_LIMIT_CONTACT_CRISIS_PER_HOUR", 30, window_seconds=3600)
admin_only = require_roles(UserRole.admin)

RECEIVED = "Thank you. Your message has been received and we will reply by email."
_CONTROL = re.compile(r"[\x00-\x1f\x7f  ]+")
_EMAIL = re.compile(r"^[^@\s<>,;\"]+@[^@\s<>,;\"]+\.[^@\s<>,;\"]+$")


class ContactIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=254)
    message: str = Field(min_length=1, max_length=1500)
    website: str = Field(default="", max_length=500)  # honeypot: hidden from people, filled in by bots
    language: Literal["en", "hi"] = "en"


class ContactOut(BaseModel):
    status: Literal["received", "crisis"]
    message: str


class ContactMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    email: str
    message: str
    high_priority: bool
    email_status: str
    created_at: datetime


def _clean(value: str) -> str:
    """Remove CR/LF and other control characters so a value can never add or break a mail header."""
    return _CONTROL.sub(" ", value).strip()


def _contact_final(ref_id: int, status: str) -> None:
    with SessionLocal() as db:
        row = db.get(ContactMessage, ref_id)
        if row is not None:
            row.email_status = outbox.email_status(status)
            db.commit()


outbox.ON_FINAL["contact_message"] = _contact_final


@router.post("/contact", response_model=ContactOut)
def submit_contact(payload: ContactIn, request: Request, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=255),
                   db: Session = Depends(get_db)):
    if not idempotency_key:
        raise HTTPException(status_code=422, detail="An Idempotency-Key header is required")
    crisis = scan_client_text({"name": _clean(payload.name), "message": payload.message}) is not None
    if not crisis:
        contact_form_limit(request)  # 429 for ordinary messages only; never for crisis text
    if payload.website:
        return {"status": "received", "message": RECEIVED}  # honeypot: look successful, save nothing
    existing = db.query(ContactMessage).filter(ContactMessage.idempotency_key == idempotency_key).first()
    if existing is not None:  # replay: same answer, no second row or email
        return ({"status": "crisis", "message": crisis_message(payload.language)} if existing.high_priority
                else {"status": "received", "message": RECEIVED})
    name, email = _clean(payload.name), _clean(payload.email)
    if not name or not _EMAIL.match(email):
        raise HTTPException(status_code=422, detail="Enter your name and a valid email address")
    if crisis and not within_limit(contact_crisis_limit, request):
        return {"status": "crisis", "message": crisis_message(payload.language)}  # fixed text, nothing saved
    row = ContactMessage(name=name, email=email, message=payload.message, idempotency_key=idempotency_key,
                         high_priority=crisis, email_status="skipped" if crisis else "pending")
    db.add(row)
    event = None
    try:
        if not crisis:  # staged with the message in one transaction: no saved message without its email, and the reverse
            db.flush()
            event = outbox.add(db, "email", f"contact:{idempotency_key}", {
                "to": os.getenv("CONTACT_TO"), "reply_to": row.email, "subject": f"[Saarthi contact] {row.name}",
                "body": f"Name: {row.name}\nEmail: {row.email}\n\n{row.message}\n"}, ref_type="contact_message", ref_id=row.id)
        db.commit()
    except IntegrityError:  # a parallel request with the same key won the race
        db.rollback()
        return {"status": "crisis" if crisis else "received", "message": crisis_message(payload.language) if crisis else RECEIVED}
    if crisis:  # fixed text only; no model, no email
        return {"status": "crisis", "message": crisis_message(payload.language)}
    assert event is not None
    status = outbox.email_status(outbox.dispatch(event.id))
    with SessionLocal() as fresh:  # the final-state hook already wrote sent/not_configured; a retrying event shows as failed
        stored = fresh.get(ContactMessage, row.id)
        if stored is not None and stored.email_status == "pending":
            stored.email_status = status
            fresh.commit()
    return {"status": "received", "message": RECEIVED}


@router.get("/admin/contact-messages", response_model=list[ContactMessageOut])
def list_contact_messages(db: Session = Depends(get_db), _=Depends(admin_only)):
    return (db.query(ContactMessage).order_by(ContactMessage.high_priority.desc(), ContactMessage.id.desc()).limit(200).all())
