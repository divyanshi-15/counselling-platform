"""Session and invoice reminders, phone numbers, and browser notifications."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import pytest
from sqlalchemy import func, select, update
from test_care_tools import kinds, pair  # noqa: F401
from test_crypto import _dump
from test_practice_money_and_calendar import bill, office  # noqa: F401
from test_regressions import _book, web, world  # noqa: F401

from backend.app import outbox, reach
from backend.app.db import SessionLocal
from backend.app.models import AvailabilitySlot, Booking, Invoice, OutboxEvent, PushSubscription
from backend.app.session_reminders import invoice_reminders, session_reminders
from backend.scripts.make_push_key import new_key

PHONE = "98765 43210"
ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc"


@pytest.fixture
def texts(monkeypatch):
    """The provider's API, faked at the network edge."""
    for k, v in {"SMS_PROVIDER": "twilio", "TWILIO_ACCOUNT_SID": "AC1", "TWILIO_AUTH_TOKEN": "t", "TWILIO_SMS_FROM": "SAARTH", "TWILIO_WHATSAPP_FROM": "+14155550100",
                 "TWILIO_WHATSAPP_TEMPLATE": "HX1"}.items():
        monkeypatch.setenv(k, v)
    sent: list[dict] = []
    monkeypatch.setattr(reach.httpx, "request", lambda method, url, **kw: sent.append(kw["data"] | {"url": url}) or httpx.Response(201))
    return sent


def _at(booking: int, starts: timedelta, booked_ago: timedelta = timedelta(days=3)) -> None:
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        row = db.get_one(Booking, booking)
        row.created_at = now - booked_ago
        db.execute(update(AvailabilitySlot).where(AvailabilitySlot.id == row.availability_slot_id).values(starts_at=now + starts, ends_at=now + starts + timedelta(minutes=50)))
        db.commit()


def _run() -> dict[str, int]:
    with SessionLocal() as db:
        return session_reminders(db)


def _staged(user_id: int) -> list[tuple[str, dict]]:
    with SessionLocal() as db:
        return [(e.kind, e.payload) for e in db.scalars(select(OutboxEvent).where(OutboxEvent.idempotency_key.like(f"day:%:{user_id}:%")).order_by(OutboxEvent.id))]


def _confirm_phone(headers, texts) -> None:
    assert web.post("/account/phone", json={"phone": PHONE}, headers=headers).status_code == 200
    code = re.search(r"\d{6}", texts[-1]["Body"]).group()
    assert web.post("/account/phone/confirm", json={"code": code}, headers=headers).json()["phone_confirmed"] is True


def test_a_day_before_and_an_hour_before_once_each(pair, texts) -> None:
    _confirm_phone(pair["client"], texts)
    assert web.put("/account/reminders", json={"session_email": True, "session_sms": True, "session_whatsapp": True}, headers=pair["client"]).status_code == 200
    _at(pair["booking"], timedelta(hours=23))
    _run()
    _run()
    events = _staged(pair["cid"])
    assert [k for k, _ in events] == ["email", "sms", "whatsapp"]
    assert "ounsel" not in str(events) and "herap" not in str(events)  # says when, not what
    assert "session_soon" not in kinds(pair["client"])
    _at(pair["booking"], timedelta(minutes=50))
    _run()
    _run()
    assert kinds(pair["client"]).count("session_soon") == 1 and kinds(pair["therapist"]).count("session_soon") == 1
    texts.clear()
    with SessionLocal() as db:
        ids = db.scalars(select(OutboxEvent.id).where(OutboxEvent.idempotency_key.like(f"day:%:{pair['cid']}:%"), OutboxEvent.kind != "email")).all()
    assert [outbox.dispatch(i) for i in ids] == ["sent", "sent"]
    assert [t["To"] for t in texts] == ["+919876543210", "whatsapp:+919876543210"] and '"1"' in texts[1]["ContentVariables"]


def test_who_is_not_reminded(pair) -> None:
    _at(pair["booking"], timedelta(hours=5), booked_ago=timedelta(minutes=5))  # booked today for today
    _run()
    assert _staged(pair["cid"]) == []
    web.put("/account/reminders", json={"session_email": False, "session_sms": False, "session_whatsapp": False}, headers=pair["client"])
    _at(pair["booking"], timedelta(hours=20))
    _run()
    assert _staged(pair["cid"]) == []


def test_a_cancelled_session_is_not_mentioned(pair) -> None:
    _at(pair["booking"], timedelta(hours=20))
    with SessionLocal() as db:
        db.get_one(Booking, pair["booking"]).status = "cancelled"
        db.commit()
    _run()
    assert _staged(pair["cid"]) == []


def test_an_unpaid_invoice_is_mentioned_once(office) -> None:
    inv = bill(office).json()["id"]
    today = datetime.now(timezone.utc).date()
    with SessionLocal() as db:
        db.get_one(Invoice, inv).due_on = today - timedelta(days=2)
        db.commit()
        invoice_reminders(db)
        invoice_reminders(db)
        [event] = db.scalars(select(OutboxEvent).where(OutboxEvent.idempotency_key == f"invoice-due:{inv}")).all()
    assert "1500" not in str(event.payload) and kinds(office["client"]).count("invoice_due") == 1


def test_phone_numbers_are_confirmed_encrypted_and_removable(pair, texts, monkeypatch) -> None:
    h = pair["client"]
    for bad in ("12345", "+14155550123", "5876543210"):
        assert web.post("/account/phone", json={"phone": bad}, headers=h).status_code == 422  # Indian mobiles only
    assert web.put("/account/reminders", json={"session_email": True, "session_sms": True, "session_whatsapp": False}, headers=h).status_code == 409
    web.post("/account/phone", json={"phone": PHONE}, headers=h)
    code = re.search(r"\d{6}", texts[-1]["Body"]).group()
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    assert web.post("/account/phone/confirm", json={"code": wrong}, headers=h).status_code == 422
    assert web.post("/account/phone/confirm", json={"code": code}, headers=pair["other"]).status_code == 410  # someone else's code
    out = web.post("/account/phone/confirm", json={"code": code}, headers=h).json()
    assert out["phone_ending"] == "3210" and _dump("9876543210") == [] and _dump(code, digits=True) == []
    assert "9876543210" in web.get("/client/export", headers=h).text
    assert web.delete("/account/phone", headers=h).json()["phone_confirmed"] is False
    assert [web.post("/account/phone", json={"phone": PHONE}, headers=h).status_code for _ in range(3)] == [200, 200, 429]
    monkeypatch.setenv("SMS_PROVIDER", "off")
    assert web.post("/account/phone", json={"phone": PHONE}, headers=pair["therapist"]).status_code == 501


def test_the_daily_limit_stops_text_messages(pair, texts, monkeypatch) -> None:
    _confirm_phone(pair["client"], texts)
    monkeypatch.setenv("SMS_DAILY_LIMIT", "0")
    assert reach.send_sms({"user_id": pair["cid"], "body": "x"}).state == "dead"


@pytest.mark.parametrize("url", ["http://fcm.googleapis.com/x", "https://127.0.0.1/x", "https://fcm.googleapis.com.evil.example/x", "https://evilpush.apple.com.example/x",
                                 "https://fcm.googleapis.com:8000/x", "https://user@fcm.googleapis.com/x", "https://redis:6379/", "not a url"])
def test_the_server_only_calls_real_push_services(url) -> None:
    assert reach.is_push_service(url) is False


def test_browser_notifications(pair, monkeypatch) -> None:
    h = pair["client"]
    assert web.post("/account/push", json={"endpoint": ENDPOINT}, headers=h).status_code == 501
    monkeypatch.setenv("VAPID_PRIVATE_KEY", new_key())
    assert web.post("/account/push", json={"endpoint": "https://redis:6379/"}, headers=h).status_code == 422
    out = web.post("/account/push", json={"endpoint": ENDPOINT}, headers=h).json()
    assert out["push_devices"] == 1 and len(out["push_key"]) == 87
    with SessionLocal() as db:
        before = db.scalar(select(func.max(OutboxEvent.id))) or 0
    for text in ("one", "two"):
        web.post(f"/messages/{pair['cid']}", json={"text": text, "key": f"key-{text}-1234"}, headers=pair["therapist"])
    with SessionLocal() as db:
        sub = db.scalar(select(PushSubscription.id).where(PushSubscription.endpoint == ENDPOINT))
        [event] = db.scalars(select(OutboxEvent).where(OutboxEvent.idempotency_key.like(f"push:{sub}:%"), OutboxEvent.id > before)).all()  # two messages, one buzz
    calls = []
    monkeypatch.setattr(reach.httpx, "request", lambda method, url, **kw: calls.append((url, kw)) or httpx.Response(410 if len(calls) > 1 else 201))
    assert outbox.dispatch(event.id) == "sent"
    url, kw = calls[0]
    token = re.search(r"t=([^,]+)", kw["headers"]["Authorization"]).group(1)
    claims = jwt.decode(token, reach._push_key(reach.os.environ["VAPID_PRIVATE_KEY"]).public_key(), algorithms=["ES256"], audience="https://fcm.googleapis.com")
    assert url == ENDPOINT and claims["sub"] and "content" not in kw and "json" not in kw  # nothing about the person leaves
    assert reach.send_push({"subscription_id": sub}).state == "dead"  # the browser is gone, so it is forgotten
    assert web.get("/account/reminders", headers=h).json()["push_devices"] == 0


def test_a_shared_browser_follows_the_last_person(pair, monkeypatch) -> None:
    monkeypatch.setenv("VAPID_PRIVATE_KEY", new_key())
    web.post("/account/push", json={"endpoint": ENDPOINT + "2"}, headers=pair["client"])
    assert web.post("/account/push/stop", json={"endpoint": ENDPOINT + "2"}, headers=pair["other"]).status_code == 200
    assert web.get("/account/reminders", headers=pair["client"]).json()["push_devices"] == 1  # not someone else's to turn off
    web.post("/account/push", json={"endpoint": ENDPOINT + "2"}, headers=pair["other"])
    assert web.get("/account/reminders", headers=pair["client"]).json()["push_devices"] == 0

