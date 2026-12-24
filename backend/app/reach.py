"""Reaching people outside the site: text messages, WhatsApp and browser notifications, and each person's choices about them.

SMS and WhatsApp go through one provider, chosen with SMS_PROVIDER: off (default), console (development: written to the log)
or twilio. Browser notifications need no provider account, only a key pair (python -m backend.scripts.make_push_key).
No message says what the session is about or who it is with, and a browser notification carries no content at all."""
from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.app import outbox
from backend.app.auth import get_current_user
from backend.app.db import SessionLocal, get_db
from backend.app.models import ContactPreference, PushSubscription, User
from backend.app.outbox import Result, sender
from backend.app.ratelimit import account_rate_limit, count_hit
from backend.app.schemas import BaseModel, MessageResponse
from backend.app.signin import public_base

router = APIRouter(tags=["reminders"])
CODE_MINUTES = 10
# Browser makers' push services. The address comes from the browser, so the server only ever calls these.
PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------- text messages and WhatsApp ----------

def provider() -> str:
    name = os.getenv("SMS_PROVIDER", "off").strip().lower()
    if name == "twilio":
        return name if os.getenv("TWILIO_ACCOUNT_SID") and os.getenv("TWILIO_AUTH_TOKEN") else "off"
    return name if name == "console" and os.getenv("APP_ENV", "development") != "production" else "off"


def sms_available() -> bool:
    return provider() == "console" or (provider() == "twilio" and bool(os.getenv("TWILIO_SMS_FROM")))


def whatsapp_available() -> bool:
    return provider() == "console" or (provider() == "twilio" and bool(os.getenv("TWILIO_WHATSAPP_FROM")) and bool(os.getenv("TWILIO_WHATSAPP_TEMPLATE")))


def _console(text: str) -> None:
    print(f"[SMS_PROVIDER=console, not sent] {text}", file=sys.stderr, flush=True)  # the logger would hide the code a developer needs


def _twilio(form: dict[str, str]) -> Result:
    sid = os.getenv("TWILIO_ACCOUNT_SID", "")
    try:
        reply = httpx.request("POST", f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", data=form,
                              auth=(sid, os.getenv("TWILIO_AUTH_TOKEN", "")), timeout=10)
    except httpx.HTTPError as exc:
        return Result("retry", type(exc).__name__)
    if reply.status_code < 300:
        return Result("sent")
    return Result("retry" if reply.status_code == 429 or reply.status_code >= 500 else "dead", f"provider status {reply.status_code}")


def _phone_of(payload: dict[str, Any]) -> str | None:
    """Reminders name the person, and the number is read only now: a number removed since then gets nothing."""
    with SessionLocal() as db:
        row = db.scalar(select(ContactPreference).where(ContactPreference.user_id == payload["user_id"]))
        return row.phone if row is not None and (row.phone_verified_at is not None or payload.get("code")) else None


def _within_daily_limit() -> bool:
    return count_hit("text_messages", _now().date().isoformat(), int(os.getenv("SMS_DAILY_LIMIT", "500")), 86400)


@sender("sms")
def send_sms(payload: dict[str, Any]) -> Result:
    """payload: user_id, body, code (true for a confirmation code)"""
    if not sms_available():
        return Result("not_configured")
    to = _phone_of(payload)
    if to is None:
        return Result("dead", "no confirmed number")
    if provider() == "console":
        _console(payload["body"])
        return Result("sent")
    if not _within_daily_limit():
        return Result("dead", "daily limit for text messages reached")
    return _twilio({"To": to, "From": os.getenv("TWILIO_SMS_FROM", ""), "Body": payload["body"]})


@sender("whatsapp")
def send_whatsapp(payload: dict[str, Any]) -> Result:
    """payload: user_id, when. WhatsApp only lets a business open a conversation with an approved template; {{1}} is the time."""
    if not whatsapp_available():
        return Result("not_configured")
    to = _phone_of(payload)
    if to is None:
        return Result("dead", "no confirmed number")
    if provider() == "console":
        _console(f"WhatsApp reminder for {payload['when']}")
        return Result("sent")
    if not _within_daily_limit():
        return Result("dead", "daily limit for text messages reached")
    return _twilio({"To": f"whatsapp:{to}", "From": f"whatsapp:{os.getenv('TWILIO_WHATSAPP_FROM', '')}", "ContentSid": os.getenv("TWILIO_WHATSAPP_TEMPLATE", ""),
                    "ContentVariables": json.dumps({"1": payload["when"]})})


# ---------- browser notifications ----------

@functools.lru_cache(maxsize=2)
def _push_key(raw: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)), "big"), ec.SECP256R1())


def push_public_key() -> str | None:
    raw = os.getenv("VAPID_PRIVATE_KEY", "")
    if not raw:
        return None
    point = _push_key(raw).public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(point).rstrip(b"=").decode()


def is_push_service(endpoint: str) -> bool:
    try:
        url = urlsplit(endpoint)
        host, port = (url.hostname or "").lower(), url.port
    except ValueError:
        return False
    return url.scheme == "https" and port in (None, 443) and not url.username and any(host == h or (h.startswith(".") and host.endswith(h)) for h in PUSH_HOSTS)


@sender("push")
def send_push(payload: dict[str, Any]) -> Result:
    """payload: subscription_id. Sends an empty push; the service worker shows a fixed sentence and opens the site."""
    public = push_public_key()
    if public is None:
        return Result("not_configured")
    with SessionLocal() as db:
        row = db.get(PushSubscription, payload["subscription_id"])
        if row is None or not is_push_service(row.endpoint):
            return Result("dead", "no such subscription")
        url = urlsplit(row.endpoint)
        token = jwt.encode({"aud": f"{url.scheme}://{url.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": os.getenv("VAPID_SUBJECT") or public_base()},
                           _push_key(os.getenv("VAPID_PRIVATE_KEY", "")), algorithm="ES256")
        try:
            reply = httpx.request("POST", row.endpoint, timeout=10, headers={"Authorization": f"vapid t={token}, k={public}", "TTL": "3600", "Content-Length": "0"})
        except httpx.HTTPError as exc:
            return Result("retry", type(exc).__name__)
        if reply.status_code in (404, 410):  # the person removed the permission or the browser
            db.delete(row)
            db.commit()
            return Result("dead", "subscription ended")
    if reply.status_code < 300:
        return Result("sent")
    return Result("retry" if reply.status_code == 429 or reply.status_code >= 500 else "dead", f"push status {reply.status_code}")


def stage_push(db: Session, user_id: int) -> None:
    """Add to the caller's transaction. The worker's relay sends it within a minute."""
    if push_public_key() is None:
        return
    for sub in db.scalars(select(PushSubscription.id).where(PushSubscription.user_id == user_id)).all():
        outbox.add(db, "push", f"push:{sub}:{secrets.token_hex(12)}", {"subscription_id": sub}, max_tries=2)


# ---------- choices ----------

class ReachOut(BaseModel):
    session_email: bool
    session_sms: bool
    session_whatsapp: bool
    phone_ending: str | None = None  # last four digits
    phone_confirmed: bool
    sms_available: bool
    whatsapp_available: bool
    push_key: str | None = None
    push_devices: int


class ReachIn(BaseModel):
    session_email: bool
    session_sms: bool
    session_whatsapp: bool


class PhoneIn(BaseModel):
    phone: str = Field(max_length=20)

    @field_validator("phone")
    @classmethod
    def _indian_mobile(cls, v: str) -> str:
        digits = re.sub(r"[\s()-]", "", v)
        m = re.fullmatch(r"(?:\+?91|0)?([6-9]\d{9})", digits)
        if not m:
            raise ValueError("Enter a 10-digit Indian mobile number")
        return f"+91{m.group(1)}"


class PhoneCodeIn(BaseModel):
    code: str = Field(pattern=r"^\s*\d{6}\s*$")


class PushIn(BaseModel):
    endpoint: str = Field(max_length=1000)


def preference(db: Session, user_id: int) -> ContactPreference | None:
    return db.scalar(select(ContactPreference).where(ContactPreference.user_id == user_id))


def _mine(db: Session, user: User) -> ContactPreference:
    row = preference(db, user.id)
    if row is None:
        row = ContactPreference(user_id=user.id, session_email=True, session_sms=False, session_whatsapp=False)
        db.add(row)
        db.flush()
    return row


@router.get("/account/reminders", response_model=ReachOut)
def my_choices(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> ReachOut:
    row = preference(db, user.id) or ContactPreference(session_email=True, session_sms=False, session_whatsapp=False)
    devices = db.scalar(select(func.count(PushSubscription.id)).where(PushSubscription.user_id == user.id)) or 0
    return ReachOut(session_email=row.session_email, session_sms=row.session_sms, session_whatsapp=row.session_whatsapp, phone_ending=row.phone[-4:] if row.phone else None,
                    phone_confirmed=row.phone_verified_at is not None, sms_available=sms_available(), whatsapp_available=whatsapp_available(),
                    push_key=push_public_key(), push_devices=devices)


@router.put("/account/reminders", response_model=ReachOut)
def set_choices(payload: ReachIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> ReachOut:
    row = _mine(db, user)
    if (payload.session_sms or payload.session_whatsapp) and row.phone_verified_at is None:
        raise HTTPException(status_code=409, detail="Confirm your phone number first")
    row.session_email, row.session_sms, row.session_whatsapp = payload.session_email, payload.session_sms, payload.session_whatsapp
    db.commit()
    return my_choices(db, user)


def _code_hash(user_id: int, code: str) -> str:
    """Six digits are quick to try, so the hash is keyed: a copy of the database alone does not reveal the code."""
    from backend.app.config import settings

    return hmac.new(settings.jwt_secret.encode(), f"phone:{user_id}:{code}".encode(), hashlib.sha256).hexdigest()


@router.post("/account/phone", response_model=MessageResponse, dependencies=[Depends(account_rate_limit)])
def add_phone(payload: PhoneIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> MessageResponse:
    if not sms_available():
        raise HTTPException(status_code=501, detail="Text messages are not available on this site yet")
    number = hashlib.sha256(payload.phone.encode()).hexdigest()[:16]
    if not count_hit("phone_code", str(user.id), 3, 3600) or not count_hit("phone_code_number", number, 5, 86400):
        raise HTTPException(status_code=429, detail="Too many codes were sent. Please try again later.")
    row, code = _mine(db, user), f"{secrets.randbelow(1_000_000):06d}"
    row.phone, row.phone_verified_at, row.session_sms, row.session_whatsapp = payload.phone, None, False, False
    row.code_hash, row.code_expires_at = _code_hash(user.id, code), _now() + timedelta(minutes=CODE_MINUTES)
    event = outbox.add(db, "sms", f"phone-code:{user.id}:{secrets.token_hex(12)}", {"user_id": user.id, "code": True, "body": f"{code} is your Saarthi code. It works for {CODE_MINUTES} minutes."}, max_tries=2)
    db.commit()
    if outbox.dispatch(event.id) != "sent":
        raise HTTPException(status_code=502, detail="The code could not be sent. Please check the number or try again later.")
    return MessageResponse(message="We have sent you a code")


@router.post("/account/phone/confirm", response_model=ReachOut, dependencies=[Depends(account_rate_limit)])
def confirm_phone(payload: PhoneCodeIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> ReachOut:
    row = preference(db, user.id)
    if row is None or row.code_hash is None or row.code_expires_at is None or row.code_expires_at <= _now():
        raise HTTPException(status_code=410, detail="This code has expired. Please ask for a new one.")
    if not count_hit("phone_confirm", str(user.id), 10, 900):
        raise HTTPException(status_code=429, detail="Too many attempts. Please wait 15 minutes and try again.")
    if not hmac.compare_digest(row.code_hash, _code_hash(user.id, payload.code.strip())):
        raise HTTPException(status_code=422, detail="That code is not right")
    row.phone_verified_at, row.code_hash, row.code_expires_at = _now(), None, None
    db.commit()
    return my_choices(db, user)


@router.delete("/account/phone", response_model=ReachOut)
def remove_phone(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> ReachOut:
    row = preference(db, user.id)
    if row is not None:
        row.phone = row.phone_verified_at = row.code_hash = row.code_expires_at = None
        row.session_sms = row.session_whatsapp = False
        db.commit()
    return my_choices(db, user)


@router.post("/account/push", response_model=ReachOut)
def add_browser(payload: PushIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> ReachOut:
    if push_public_key() is None:
        raise HTTPException(status_code=501, detail="Browser notifications are not available on this site yet")
    if not is_push_service(payload.endpoint):
        raise HTTPException(status_code=422, detail="This browser's notification service is not supported")
    row = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == payload.endpoint))
    if row is None:
        if (db.scalar(select(func.count(PushSubscription.id)).where(PushSubscription.user_id == user.id)) or 0) >= 10:
            raise HTTPException(status_code=409, detail="Notifications are already on in ten browsers. Turn one off first.")
        db.add(PushSubscription(user_id=user.id, endpoint=payload.endpoint))
    else:
        row.user_id = user.id  # a shared browser belongs to whoever turned it on last
    db.commit()
    return my_choices(db, user)


@router.post("/account/push/stop", response_model=ReachOut)
def remove_browser(payload: PushIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> ReachOut:
    db.execute(delete(PushSubscription).where(PushSubscription.endpoint == payload.endpoint, PushSubscription.user_id == user.id))
    db.commit()
    return my_choices(db, user)
