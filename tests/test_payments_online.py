"""Online payments, refunds, session packages and late-cancellation fees. Razorpay is faked at the network edge."""
from __future__ import annotations

import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, update
from test_care_tools import kinds, pair  # noqa: F401
from test_crypto import _dump
from test_practice_money_and_calendar import bill, office, settings  # noqa: F401
from test_regressions import _book, web, world  # noqa: F401

from backend.app import gateway
from backend.app.db import SessionLocal
from backend.app.models import AvailabilitySlot, Booking, ClientPackage, Invoice, OnlinePayment, Refund

KEYS = {"key_id": "rzp_test_abcdefgh1234", "key_secret": "keysecret-9431", "webhook_secret": "hooksecret-7752"}


class Provider:
    def __init__(self) -> None:
        self.links: dict[str, dict] = {}
        self.calls: list[tuple[str, str, dict | None]] = []
        self.fail: str | None = None

    def __call__(self, method, url, **kw):
        path, body = url.removeprefix(gateway.API), kw.get("json")
        self.calls.append((method, path, body))
        if self.fail == "keys":
            return httpx.Response(401, json={})
        if path.endswith("/refund"):
            if self.fail == "silent":
                raise httpx.ReadTimeout("no answer")
            return httpx.Response(400, json={}) if self.fail == "refuse" else httpx.Response(200, json={"id": f"rfnd_{uuid4().hex[:8]}"})
        if method == "POST" and path == "/payment_links":
            ref = f"plink_{uuid4().hex[:12]}"
            self.links[ref] = {"id": ref, "status": "created", "short_url": f"https://rzp.io/i/{ref}", "amount": body["amount"], "amount_paid": 0, "payments": None}
            return httpx.Response(200, json=self.links[ref])
        if path.endswith("/cancel"):
            self.links[path.split("/")[2]]["status"] = "cancelled"
            return httpx.Response(200, json={})
        return httpx.Response(200, json=self.links.get(path.rsplit("/", 1)[1], {}))

    def pay(self, ref: str, amount: int | None = None) -> str:
        link, pay = self.links[ref], f"pay_{uuid4().hex[:12]}"
        link |= {"status": "paid", "amount_paid": amount or link["amount"], "payments": [{"payment_id": pay, "status": "captured"}]}
        return pay


@pytest.fixture
def shop(office, monkeypatch):  # noqa: F811
    provider = Provider()
    monkeypatch.setattr(gateway.httpx, "request", provider)
    settings(office)
    assert web.put(f"/owner/practices/{office['pid']}/gateway", json=KEYS, headers=office["owner"]).status_code == 200
    return office | {"provider": provider}


def _hook(shop, ref, pay, amount, secret=KEYS["webhook_secret"], pid=None):
    raw = json.dumps({"event": "payment_link.paid", "payload": {"payment_link": {"entity": {"id": ref, "amount_paid": amount}}, "payment": {"entity": {"id": pay, "amount": amount}}}}).encode()
    return web.post(f"/payments/razorpay/{pid or shop['pid']}", content=raw,
                    headers={"Content-Type": "application/json", "X-Razorpay-Signature": hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()})


def _open(shop, inv) -> str:
    out = web.post(f"/invoices/{inv}/checkout", headers=shop["client"])
    assert out.status_code == 200, out.text
    return out.json()["url"].rsplit("/", 1)[1]


def _paid_online(shop, amount="1500") -> int:
    inv = bill(shop, amount).json()["id"]
    shop["provider"].pay(_open(shop, inv))
    assert web.post(f"/invoices/{inv}/checkout/check", headers=shop["client"]).json()["status"] == "paid"
    return inv


def test_paying_online(shop) -> None:
    inv, provider = bill(shop).json()["id"], shop["provider"]
    assert web.get(f"/invoices/{inv}", headers=shop["client"]).json()["online"] is True
    ref = _open(shop, inv)
    assert _open(shop, inv) == ref  # pressing Pay twice opens the same page
    sent = next(b for m, p, b in provider.calls if p == "/payment_links")
    assert "Couples" not in str(sent) and "@example.com" not in str(sent) and "Client" not in str(sent)
    assert web.post(f"/invoices/{inv}/checkout/check", headers=shop["client"]).json()["status"] == "due"  # coming back proves nothing
    provider.pay(ref)
    for _ in range(2):
        out = web.post(f"/invoices/{inv}/checkout/check", headers=shop["client"]).json()
    assert out["status"] == "paid" and out["method"] == "online" and out["online"] is False
    assert kinds(shop["client"]).count("payment_confirmed") == 1 and kinds(shop["therapist"]).count("payment_online") == 1
    assert web.post(f"/invoices/{inv}/checkout", headers=shop["client"]).status_code == 409


def test_only_a_signed_webhook_counts(shop) -> None:
    inv = bill(shop).json()["id"]
    ref = _open(shop, inv)
    status = lambda: web.get(f"/invoices/{inv}", headers=shop["client"]).json()["status"]  # noqa: E731
    assert _hook(shop, ref, "pay_1", 150000, secret="wrong-secret").status_code == 401
    assert _hook(shop, ref, "pay_1", 150000, secret="", pid=999_999).status_code == 401  # a practice without keys has no secret to match
    assert _hook(shop, ref, "pay_1", 100).status_code == 200 and status() == "due"  # signed, but for less than the invoice
    with ThreadPoolExecutor(4) as pool:
        assert {r.status_code for r in pool.map(lambda _: _hook(shop, ref, "pay_1", 150000), range(4))} == {200}
    assert status() == "paid" and kinds(shop["therapist"]).count("payment_online") == 1


def test_the_sweep_finds_missed_payments_and_closes_unneeded_pages(shop) -> None:
    missed, settled = bill(shop).json()["id"], bill(shop).json()["id"]
    a, b = _open(shop, missed), _open(shop, settled)
    shop["provider"].pay(a)
    web.post(f"/invoices/{settled}/confirm", json={"method": "cash"}, headers=shop["therapist"])
    with SessionLocal() as db:
        db.execute(update(OnlinePayment).where(OnlinePayment.invoice_id.in_((missed, settled))).values(created_at=datetime.now(timezone.utc) - timedelta(minutes=5)))
        db.commit()
    gateway.sweep()
    assert web.get(f"/invoices/{missed}", headers=shop["client"]).json()["status"] == "paid" and shop["provider"].links[b]["status"] == "cancelled"


def test_paying_twice_is_flagged_for_the_therapist(shop) -> None:
    inv = bill(shop).json()["id"]
    ref = _open(shop, inv)
    web.post(f"/invoices/{inv}/confirm", json={"method": "cash"}, headers=shop["therapist"])
    _hook(shop, ref, "pay_2", 150000)
    assert "payment_twice" in kinds(shop["therapist"])
    assert web.get(f"/invoices/{inv}", headers=shop["therapist"]).json()["method"] == "cash"


def test_keys_are_write_only_encrypted_and_test_mode_only(shop, monkeypatch) -> None:
    url = f"/owner/practices/{shop['pid']}/gateway"
    out = web.get(url, headers=shop["owner"])
    assert out.json()["connected"] is True and out.json()["key_ending"] == "1234"
    assert KEYS["key_secret"] not in out.text and KEYS["webhook_secret"] not in out.text and _dump(KEYS["key_secret"]) == []
    live = KEYS | {"key_id": "rzp_live_abcdefgh1234"}
    assert web.put(url, json=live, headers=shop["owner"]).status_code == 422
    monkeypatch.setenv("RAZORPAY_ALLOW_LIVE", "1")
    assert web.put(url, json=live, headers=shop["owner"]).json()["live"] is True
    shop["provider"].fail = "keys"
    assert web.put(url, json=KEYS, headers=shop["owner"]).status_code == 422
    shop["provider"].fail = None
    _open(shop, bill(shop).json()["id"])
    assert web.delete(url, headers=shop["owner"]).status_code == 409  # someone may be paying right now


def test_refunds(shop) -> None:
    inv = _paid_online(shop)
    url, provider = f"/invoices/{inv}/refund", shop["provider"]
    ask = lambda amount, key, method="online": web.post(url, json={"amount": amount, "key": key, "method": method}, headers=shop["therapist"])  # noqa: E731
    assert ask("1500.01", "refund-key-0").status_code == 422
    with ThreadPoolExecutor(4) as pool:  # four impatient clicks, one refund
        assert {r.status_code for r in pool.map(lambda _: ask("500", "refund-key-1"), range(4))} <= {200, 409}
    assert len([1 for _, p, _ in provider.calls if p.endswith("/refund")]) == 1
    seen = web.get(f"/invoices/{inv}", headers=shop["client"]).json()
    assert seen["status"] == "paid" and seen["refunded"] == 50000 and "refund" in kinds(shop["client"])
    provider.fail = "refuse"
    assert ask("100", "refund-key-2").status_code == 502
    provider.fail = "silent"
    assert ask("100", "refund-key-3").status_code == 502
    provider.fail = None
    assert ask("100", "refund-key-4").status_code == 409  # unknown whether the last one went through, so nothing more is sent
    assert web.get(f"/invoices/{inv}", headers=shop["therapist"]).json()["refund_unclear"] is True
    assert web.get(f"/invoices/{inv}", headers=shop["client"]).json()["refund_unclear"] is False
    assert web.post(f"{url}/resolve", json={"went_through": True}, headers=shop["therapist"]).json()["refunded"] == 60000
    assert ask("900", "refund-key-5", "cash").json()["status"] == "refunded"
    totals = web.get(f"/owner/practices/{shop['pid']}/invoices", headers=shop["owner"]).json()
    assert totals["received_this_month"] == 0


def test_a_cash_invoice_is_not_refunded_online(shop) -> None:
    inv = bill(shop).json()["id"]
    body = {"amount": "10", "key": "refund-key-9", "method": "online"}
    assert web.post(f"/invoices/{inv}/refund", json=body, headers=shop["therapist"]).status_code == 409  # not paid
    web.post(f"/invoices/{inv}/confirm", json={"method": "cash"}, headers=shop["therapist"])
    assert web.post(f"/invoices/{inv}/refund", json=body, headers=shop["therapist"]).status_code == 409
    with SessionLocal() as db:
        assert db.scalars(select(Refund).where(Refund.invoice_id == inv)).all() == []


def test_other_people_cannot_pay_refund_or_connect(shop) -> None:
    inv = _paid_online(shop)
    for path, body in ((f"/invoices/{inv}/checkout", None), (f"/invoices/{inv}/checkout/check", None)):
        assert web.post(path, json=body, headers=shop["other"]).status_code == 404
        assert web.post(path, json=body, headers=shop["owner"]).status_code == 403
    for who, code in (("client", 403), ("owner", 403), ("other", 403)):
        assert web.post(f"/invoices/{inv}/refund", json={"amount": "1", "key": "refund-key-x", "method": "cash"}, headers=shop[who]).status_code == code
    assert web.get(f"/owner/practices/{shop['pid']}/gateway", headers=shop["therapist"]).status_code == 403


# ---------- packages ----------

def _offer(shop, **changes):
    return web.post("/therapists/me/packages", json={"title": "Four sessions", "sessions": 2, "price": "2600", "valid_days": 90} | changes, headers=shop["therapist"])


def _package(shop) -> dict:
    return web.get("/client/packages", headers=shop["client"]).json()["items"][0]


def _slot(shop, starts: timedelta) -> int:
    with SessionLocal() as db:
        tid = db.get_one(Booking, shop["booking"]).availability_slot_id
        profile = db.get_one(AvailabilitySlot, tid).therapist_id
        at = datetime.now(timezone.utc) + starts
        row = AvailabilitySlot(therapist_id=profile, starts_at=at, ends_at=at + timedelta(minutes=50))
        db.add(row)
        db.commit()
        return row.id


def _reserve(shop, slot) -> int:
    out = web.post("/bookings", json={"availability_slot_id": slot}, headers=shop["client"])
    assert out.status_code == 200, out.text
    with SessionLocal() as db:
        return db.scalars(select(Booking.id).where(Booking.availability_slot_id == slot, Booking.status != "cancelled")).one()


def _invoice_of(booking: int) -> Invoice | None:
    with SessionLocal() as db:
        return db.scalar(select(Invoice).where(Invoice.booking_id == booking, Invoice.status != "void"))


def test_a_package_pays_for_sessions_once_it_is_paid(shop) -> None:
    settings(shop, invoice_on_booking=True)
    offer = _offer(shop).json()["id"]
    key = {"key": "buy-key-1234"}
    first = web.post(f"/packages/{offer}/buy", json=key, headers=shop["client"]).json()["invoice_id"]
    assert web.post(f"/packages/{offer}/buy", json=key, headers=shop["client"]).json()["invoice_id"] == first
    assert _package(shop)["status"] == "to_pay"
    unpaid = _reserve(shop, _slot(shop, timedelta(days=5)))
    assert _invoice_of(unpaid) is not None and _package(shop)["left"] == 2  # an unpaid package pays for nothing
    web.post(f"/invoices/{first}/confirm", json={"method": "upi"}, headers=shop["therapist"])
    a = _reserve(shop, _slot(shop, timedelta(days=6)))
    assert _invoice_of(a) is None and _package(shop)["left"] == 1
    assert web.post(f"/bookings/{a}/cancel", headers=shop["client"]).status_code == 200 and _package(shop)["left"] == 2  # cancelled in time
    for day in (7, 8):
        _reserve(shop, _slot(shop, timedelta(days=day)))
    assert _package(shop)["status"] == "used"
    assert _invoice_of(_reserve(shop, _slot(shop, timedelta(days=9)))) is not None  # back to paying one by one
    assert web.get(f"/clients/{shop['cid']}/packages", headers=shop["therapist"]).json()["items"][0]["left"] == 0
    assert "Four sessions" in web.get("/client/export", headers=shop["client"]).text


def test_a_package_is_not_used_after_it_ends(shop) -> None:
    settings(shop, invoice_on_booking=True)
    inv = web.post(f"/packages/{_offer(shop).json()['id']}/buy", json={"key": "buy-key-5678"}, headers=shop["client"]).json()["invoice_id"]
    web.post(f"/invoices/{inv}/confirm", json={"method": "upi"}, headers=shop["therapist"])
    with SessionLocal() as db:
        db.execute(update(ClientPackage).where(ClientPackage.invoice_id == inv).values(expires_on=datetime.now(timezone.utc).date() + timedelta(days=3)))
        db.commit()
    assert _invoice_of(_reserve(shop, _slot(shop, timedelta(days=6)))) is not None
    web.post(f"/invoices/{inv}/refund", json={"amount": "2600", "key": "refund-key-p", "method": "upi"}, headers=shop["therapist"])
    assert _package(shop)["status"] == "ended"


def test_withdrawing_an_offer_keeps_what_was_bought(shop) -> None:
    offer = _offer(shop).json()["id"]
    web.post(f"/packages/{offer}/buy", json={"key": "buy-key-9999"}, headers=shop["client"])
    assert web.delete(f"/therapists/me/packages/{offer}", headers=shop["therapist"]).json()["items"] == []
    assert _package(shop)["title"] == "Four sessions"
    assert web.post(f"/packages/{offer}/buy", json={"key": "buy-key-0000"}, headers=shop["other"]).status_code == 404
    assert web.post("/therapists/me/packages", json={}, headers=shop["client"]).status_code == 403


# ---------- late cancellation ----------

def test_late_cancellation_needs_a_rule_and_consent(shop) -> None:
    b = _reserve(shop, _slot(shop, timedelta(hours=3)))
    assert web.post(f"/bookings/{b}/cancel?accept_fee=true", headers=shop["client"]).status_code == 409  # no rule: ask the therapist
    settings(shop, late_cancel_percent=50, tax_percent="18", gstin="29ABCDE1234F1Z5")
    mine = lambda: next(i for i in web.get("/client/bookings", headers=shop["client"]).json()["items"] if i["id"] == b)  # noqa: E731
    assert mine()["late_fee"] == 88500 and mine()["can_change"] is False
    assert web.post(f"/bookings/{b}/cancel", headers=shop["client"]).status_code == 409  # not without saying yes to the fee
    assert web.post(f"/bookings/{b}/cancel?accept_fee=true", headers=shop["client"]).status_code == 200
    fees = [i for i in web.get("/client/invoices", headers=shop["client"]).json()["items"] if i["description"] == "Late cancellation"]
    assert [f["total"] for f in fees] == [88500]


def test_a_therapist_cancelling_late_costs_the_client_nothing(shop) -> None:
    settings(shop, late_cancel_percent=50, invoice_on_booking=True)
    b = _reserve(shop, _slot(shop, timedelta(hours=3)))
    assert web.post(f"/bookings/{b}/cancel", headers=shop["therapist"]).status_code == 200
    assert _invoice_of(b) is None and "Late cancellation" not in web.get("/client/invoices", headers=shop["client"]).text


def test_a_late_cancellation_keeps_the_package_session(shop) -> None:
    settings(shop, late_cancel_percent=50)
    inv = web.post(f"/packages/{_offer(shop).json()['id']}/buy", json={"key": "buy-key-late"}, headers=shop["client"]).json()["invoice_id"]
    web.post(f"/invoices/{inv}/confirm", json={"method": "upi"}, headers=shop["therapist"])
    b = _reserve(shop, _slot(shop, timedelta(hours=3)))
    assert web.post(f"/bookings/{b}/cancel?accept_fee=true", headers=shop["client"]).status_code == 200
    assert _package(shop)["left"] == 1 and "Late cancellation" not in web.get("/client/invoices", headers=shop["client"]).text
