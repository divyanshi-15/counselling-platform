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
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app import outbox
from backend.app.auth import require_roles
from backend.app.clinical import scan_client_text
from backend.app.db import SessionLocal, get_db
from backend.app.models import ContactMessage, Practice, User, UserRole
from backend.app.ratelimit import contact_rate_limit, rate_limit, within_limit
from backend.app.safety import crisis_message

log = logging.getLogger(__name__)
router = APIRouter(tags=["contact"])
contact_form_limit = rate_limit("contact_form", "RATE_LIMIT_CONTACT_PER_HOUR", 5, window_seconds=3600)
# Crisis text is never refused: it gets the fixed message even over the normal limit. This higher cap only stops a flood
# of fake crisis messages from filling the admin queue; past it the fixed message is still shown but nothing is saved.
contact_crisis_limit = rate_limit("contact_crisis", "RATE_LIMIT_CONTACT_CRISIS_PER_HOUR", 30, window_seconds=3600)
admin_only = require_roles(UserRole.admin)
owner_only = require_roles(UserRole.practice_owner)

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


class PracticeContactIn(BaseModel):
    """A visitor writing to one practice from its public page."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=254)
    practice: str = Field(min_length=1, max_length=255)
    slug: str | None = Field(default=None, max_length=120)
    message: str = Field(min_length=1, max_length=1500)


class ContactOut(BaseModel):
    status: Literal["received", "crisis"]
    message: str


class PracticeContactOut(BaseModel):
    status: Literal["sent", "crisis"]
    message: str


class EnquiryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    email: str
    message: str
    created_at: datetime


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
        return ({"status": "crisis", "message": crisis_message(payload.language, alerted=False)} if existing.high_priority
                else {"status": "received", "message": RECEIVED})
    name, email = _clean(payload.name), _clean(payload.email)
    if not name or not _EMAIL.match(email):
        raise HTTPException(status_code=422, detail="Enter your name and a valid email address")
    if crisis and not within_limit(contact_crisis_limit, request):
        return {"status": "crisis", "message": crisis_message(payload.language, alerted=False)}  # fixed text, nothing saved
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
        return {"status": "crisis" if crisis else "received", "message": crisis_message(payload.language, alerted=False) if crisis else RECEIVED}
    if crisis:  # fixed text only; no model, no email
        return {"status": "crisis", "message": crisis_message(payload.language, alerted=False)}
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
    return (db.query(ContactMessage).filter(ContactMessage.practice_id.is_(None)).order_by(ContactMessage.high_priority.desc(), ContactMessage.id.desc()).limit(200).all())


# ---------- enquiries to one practice ----------

@router.post("/practices/contact", response_model=PracticeContactOut)
def contact_practice(payload: PracticeContactIn, request: Request, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=255),
                     db: Session = Depends(get_db)):
    """Saved first, then emailed to the practice owner, so an enquiry is never lost when email is down or not set up.
    A name that does not match a listed practice goes to the platform inbox instead."""
    if scan_client_text({"name": _clean(payload.name), "message": payload.message}):
        # Fixed crisis text, never rate limited; the message is not forwarded or saved, so there is nothing to flood.
        return {"status": "crisis", "message": crisis_message("hi" if re.search("[\u0900-\u097f]", payload.message) else "en", alerted=False)}
    contact_rate_limit(request)
    name, email = _clean(payload.name), _clean(payload.email)
    if not name or not _EMAIL.match(email):
        raise HTTPException(status_code=422, detail="Enter your name and a valid email address")
    practice = None
    if payload.slug:
        practice = db.query(Practice).filter(Practice.slug == payload.slug, Practice.status == "published", Practice.verified.is_(True)).first()
        if practice is None:
            raise HTTPException(status_code=404, detail="Practice not found")
    owner = db.get(User, practice.owner_id) if practice else None
    key = f"practice-contact:{idempotency_key}" if idempotency_key else f"practice-contact:{uuid4().hex}"
    thanks = f"Thank you. {practice.name if practice else 'The team'} has your message and will reply by email."
    if db.query(ContactMessage.id).filter(ContactMessage.idempotency_key == key).first() is not None:
        return {"status": "sent", "message": thanks}
    row = ContactMessage(name=name, email=email, message=payload.message, idempotency_key=key, email_status="pending",
                         practice_id=practice.id if practice else None)
    db.add(row)
    try:
        db.flush()
        event = outbox.add(db, "email", key, {
            "to": owner.email if owner else os.getenv("CONTACT_TO"), "reply_to": email,
            "subject": f"New enquiry for {_clean(practice.name if practice else payload.practice)}",
            "body": f"Name: {name}\nEmail: {email}\n\n{payload.message}\n"}, ref_type="contact_message", ref_id=row.id)
        db.commit()
    except IntegrityError:  # a parallel request with the same key won the race
        db.rollback()
        return {"status": "sent", "message": thanks}
    outbox.dispatch(event.id)
    return {"status": "sent", "message": thanks}


@router.get("/owner/practices/{practice_id}/enquiries", response_model=list[EnquiryOut])
def practice_enquiries(practice_id: int, db: Session = Depends(get_db), user: User = Depends(owner_only)):
    practice = db.get(Practice, practice_id)
    if practice is None or practice.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Practice not found")
    return (db.query(ContactMessage).filter(ContactMessage.practice_id == practice.id, ContactMessage.high_priority.is_(False))
            .order_by(ContactMessage.id.desc()).limit(100).all())
