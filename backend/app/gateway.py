"""Paying an invoice online, and refunds. Each practice connects its own Razorpay account, so the money goes straight to the
practice and never through Saarthi. The client pays on Razorpay's own page: no card details and no Razorpay script here.
Razorpay is told the amount and the invoice number, never who the client is or what the invoice is for.

An invoice becomes paid only on Razorpay's word: a signed webhook, or its answer when we ask. Test keys only, unless the
server allows live ones (RAZORPAY_ALLOW_LIVE=1). PAYMENTS_FAKE=1 pays at once without any provider (development and tests)."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth import require_roles
from backend.app.billing import InvoiceOut, _invoice, _own_practice, _paise, _present, owner
from backend.app.db import SessionLocal, get_db, system_privileges
from backend.app.models import AuditLog, ClientPackage, Invoice, OnlinePayment, Practice, Refund, User, UserRole
from backend.app.notifications import notify_user
from backend.app.ratelimit import client_rate_limit
from backend.app.schemas import BaseModel
from backend.app.signin import public_base

log = logging.getLogger(__name__)
router = APIRouter(tags=["payments"])
API = "https://api.razorpay.com/v1"
LINK_HOURS = 24


def _now() -> datetime:
    return datetime.now(timezone.utc)


class GatewayError(Exception):
    """The provider said no. The text is ours, never the provider's, so nothing unexpected reaches the page."""


class NoAnswer(GatewayError):
    """Nothing came back, so it is unknown whether it happened."""


@dataclass(frozen=True)
class Link:
    ref: str
    url: str


@dataclass(frozen=True)
class LinkState:
    status: str  # open | paid | closed
    payment_ref: str | None = None
    amount: int = 0


class Gateway(Protocol):
    def open_link(self, invoice: Invoice, expires: datetime) -> Link: ...
    def state(self, ref: str) -> LinkState: ...
    def cancel(self, ref: str) -> None: ...
    def refund(self, payment_ref: str, amount: int) -> str: ...


class Razorpay:
    def __init__(self, keys: dict[str, str]) -> None:
        self.auth = (keys["key_id"], keys["key_secret"])

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            reply = httpx.request(method, f"{API}{path}", json=body, auth=self.auth, timeout=15)
        except httpx.HTTPError as exc:
            raise NoAnswer("Razorpay could not be reached. Please try again in a few minutes.") from exc
        if reply.status_code == 401:
            raise GatewayError("Razorpay did not accept the practice's keys")
        if reply.status_code >= 500:
            raise NoAnswer("Razorpay is having trouble. Please try again in a few minutes.")
        if reply.status_code >= 400:
            raise GatewayError(f"Razorpay refused this (status {reply.status_code})")
        return dict(reply.json())

    def check_keys(self) -> None:
        self._call("GET", "/payment_links?count=1")

    def open_link(self, invoice: Invoice, expires: datetime) -> Link:
        out = self._call("POST", "/payment_links", {
            "amount": invoice.total, "currency": "INR", "accept_partial": False, "expire_by": int(expires.timestamp()), "reference_id": f"{invoice.number}-{uuid4().hex[:8]}",
            "description": f"Invoice {invoice.number}", "notify": {"sms": False, "email": False}, "reminder_enable": False,
            "callback_url": f"{public_base()}/client/invoices/{invoice.id}?returned=1", "callback_method": "get"})
        host = (urlsplit(str(out["short_url"])).hostname or "").lower()
        if not str(out["short_url"]).startswith("https://") or not (host == "rzp.io" or host.endswith(".razorpay.com")):
            raise GatewayError("Razorpay returned an unexpected address")
        return Link(str(out["id"]), str(out["short_url"]))

    def state(self, ref: str) -> LinkState:
        out = self._call("GET", f"/payment_links/{ref}")
        if out.get("status") == "paid":
            paid = next((p for p in out.get("payments") or [] if p.get("status") == "captured"), None)
            if paid is not None:
                return LinkState("paid", str(paid["payment_id"]), int(out.get("amount_paid") or 0))
        return LinkState("closed" if out.get("status") in ("cancelled", "expired") else "open")

    def cancel(self, ref: str) -> None:
        self._call("POST", f"/payment_links/{ref}/cancel")

    def refund(self, payment_ref: str, amount: int) -> str:
        return str(self._call("POST", f"/payments/{payment_ref}/refund", {"amount": amount})["id"])


class FakeGateway:
    def open_link(self, invoice: Invoice, expires: datetime) -> Link:
        return Link(f"fake_{uuid4().hex}_{invoice.total}", f"{public_base()}/client/invoices/{invoice.id}?returned=1")

    def state(self, ref: str) -> LinkState:
        return LinkState("paid", f"fakepay_{ref.split('_')[1][:12]}", int(ref.rsplit("_", 1)[1]))

    def cancel(self, ref: str) -> None:
        return None

    def refund(self, payment_ref: str, amount: int) -> str:
        return f"fakeref_{uuid4().hex[:12]}"


def fake_enabled() -> bool:
    return os.getenv("PAYMENTS_FAKE", "0") == "1" and os.getenv("APP_ENV", "development") != "production"


def _usable(keys: dict | None) -> bool:
    return bool(keys) and (str(keys.get("key_id", "")).startswith("rzp_test_") or os.getenv("RAZORPAY_ALLOW_LIVE", "0") == "1")  # type: ignore[union-attr]


def gateway_for(practice: Practice | None) -> Gateway | None:
    if practice is None:
        return None
    if practice.gateway and _usable(practice.gateway):
        return Razorpay(practice.gateway)
    return FakeGateway() if fake_enabled() else None


# ---------- the client pays ----------

class CheckoutOut(BaseModel):
    url: str


def settle(db: Session, payment_id: int, state: LinkState) -> bool:
    """Record what the provider said. Safe to repeat; runs with system privileges and commits."""
    row = db.scalar(select(OnlinePayment).where(OnlinePayment.id == payment_id).with_for_update().execution_options(populate_existing=True))
    if row is None or row.status == "paid" or state.status == "open":
        return False
    if state.status == "closed":
        row.status = "closed"
        db.commit()
        return False
    if state.amount != row.amount:
        log.error("online payment %s: the provider reports a different amount", row.id)
        db.rollback()
        return False
    row.status, row.payment_ref = "paid", state.payment_ref
    inv = db.scalars(select(Invoice).where(Invoice.id == row.invoice_id).with_for_update().execution_options(populate_existing=True)).one()
    twice = inv.status in ("paid", "refunded")
    if not twice:  # a cancelled invoice counts too: the money did arrive, and only a paid invoice can be refunded
        inv.status, inv.method, inv.reference, inv.paid_at, inv.voided_at = "paid", "online", state.payment_ref, _now(), None
        notify_user(db, inv.client_id, "payment_confirmed", f"/client/invoices/{inv.id}")
    notify_user(db, inv.therapist_user_id, "payment_twice" if twice else "payment_online", "/therapist/payments")
    db.add(AuditLog(action="invoice.paid_twice" if twice else "invoice.paid", actor_id=inv.client_id, entity_type="invoice", entity_id=inv.id, details={"method": "online"}))
    db.commit()
    return True


def _refresh(db: Session, rows: list[OnlinePayment]) -> None:
    """Ask the provider about pages that were still open. Expects system privileges."""
    for row in rows:
        gateway = gateway_for(db.get(Practice, row.practice_id))
        if gateway is not None:
            try:
                settle(db, row.id, gateway.state(row.provider_ref))
            except GatewayError:
                log.warning("online payment %s: status not available", row.id)


@router.post("/invoices/{invoice_id}/checkout", dependencies=[Depends(client_rate_limit)], response_model=CheckoutOut)
def checkout(invoice_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> CheckoutOut:
    _invoice(db, invoice_id, user)
    with system_privileges(db):  # clients cannot write invoices or payments themselves
        inv = db.scalars(select(Invoice).where(Invoice.id == invoice_id).with_for_update().execution_options(populate_existing=True)).one()
        gateway = gateway_for(db.get(Practice, inv.practice_id))
        if gateway is None:
            raise HTTPException(status_code=409, detail="This practice does not take online payments yet")
        if inv.status != "due":
            raise HTTPException(status_code=409, detail="This invoice is not waiting for a payment")
        ready = db.scalar(select(OnlinePayment).where(OnlinePayment.invoice_id == inv.id, OnlinePayment.status == "open", OnlinePayment.amount == inv.total,
                                                      OnlinePayment.expires_at > _now() + timedelta(minutes=20)).order_by(OnlinePayment.id.desc()))
        if ready is None:
            expires = _now() + timedelta(hours=LINK_HOURS)
            try:
                link = gateway.open_link(inv, expires)
            except GatewayError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            ready = OnlinePayment(practice_id=inv.practice_id, invoice_id=inv.id, client_id=inv.client_id, therapist_user_id=inv.therapist_user_id, amount=inv.total,
                                  provider_ref=link.ref, url=link.url, status="open", expires_at=expires)
            db.add(ready)
        url = ready.url
        db.commit()
    return CheckoutOut(url=url)


@router.post("/invoices/{invoice_id}/checkout/check", dependencies=[Depends(client_rate_limit)], response_model=InvoiceOut)
def check_payment(invoice_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> InvoiceOut:
    """The client came back from the payment page. What the address bar says proves nothing, so ask the provider."""
    _invoice(db, invoice_id, user)
    with system_privileges(db):
        _refresh(db, list(db.scalars(select(OnlinePayment).where(OnlinePayment.invoice_id == invoice_id, OnlinePayment.status == "open"))))
    db.expire_all()
    return _present(db, [_invoice(db, invoice_id, user)])[0]


async def _raw_body(request: Request) -> bytes:
    """The exact bytes: the signature covers them, not what they parse to."""
    body = b""
    async for part in request.stream():
        body += part
        if len(body) > 200_000:
            raise HTTPException(status_code=413, detail="Too large")
    return body


@router.post("/payments/razorpay/{practice_id}", include_in_schema=False)
def razorpay_webhook(practice_id: int, request: Request, raw: bytes = Depends(_raw_body), db: Session = Depends(get_db)) -> dict[str, str]:
    """Razorpay calls this when a payment goes through. Only a body signed with the practice's webhook secret counts."""
    with system_privileges(db):
        practice = db.get(Practice, practice_id)
        secret = str((practice.gateway or {}).get("webhook_secret", "")) if practice is not None else ""
        expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not secret or not hmac.compare_digest(expected, request.headers.get("x-razorpay-signature", "")):
            raise HTTPException(status_code=401, detail="Bad signature")
        try:
            event = json.loads(raw)
            if event.get("event") != "payment_link.paid":
                return {"status": "ignored"}
            link, payment = event["payload"]["payment_link"]["entity"], event["payload"]["payment"]["entity"]
            state = LinkState("paid", str(payment["id"]), int(link.get("amount_paid") or payment["amount"]))
            ref = str(link["id"])
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise HTTPException(status_code=422, detail="Unexpected body") from exc
        row = db.scalar(select(OnlinePayment).where(OnlinePayment.provider_ref == ref, OnlinePayment.practice_id == practice_id))
        if row is not None:
            settle(db, row.id, state)
    return {"status": "ok"}


def sweep() -> int:
    """Every few minutes: learn about payments whose webhook never came, and close pages whose invoice no longer needs paying."""
    with SessionLocal() as db:
        rows = db.scalars(select(OnlinePayment).where(OnlinePayment.status == "open", OnlinePayment.created_at < _now() - timedelta(minutes=2)).order_by(OnlinePayment.id).limit(100)).all()
        for row in rows:
            gateway = gateway_for(db.get(Practice, row.practice_id))
            inv = db.get(Invoice, row.invoice_id)
            if gateway is None or inv is None:
                continue
            try:
                state = gateway.state(row.provider_ref)
                if state.status == "open" and inv.status != "due":
                    gateway.cancel(row.provider_ref)
                    state = LinkState("closed")
                settle(db, row.id, state)
            except GatewayError:
                log.warning("online payment %s: status not available", row.id)
                db.rollback()
        return len(rows)


# ---------- refunds ----------

class RefundIn(BaseModel):
    amount: Decimal = Field(gt=0, le=200_000, decimal_places=2)  # rupees
    sessions: int | None = Field(default=None, ge=0, le=100)  # for a package: how many unused sessions this money was for
    key: str = Field(min_length=8, max_length=64)
    method: Literal["online", "upi", "cash", "bank", "other"]
    reference: str | None = Field(default=None, max_length=40, pattern=r"^[A-Za-z0-9/-]*$")


@router.post("/invoices/{invoice_id}/refund", response_model=InvoiceOut)
def refund(invoice_id: int, payload: RefundIn, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.therapist))) -> InvoiceOut:
    """`online` sends the money back through Razorpay to where it came from. Any other method records what the therapist already did."""
    inv = _invoice(db, invoice_id, user)
    if db.scalar(select(Refund.id).where(Refund.invoice_id == inv.id, Refund.client_key == payload.key)) is not None:
        return _present(db, [inv])[0]
    amount = _paise(payload.amount)
    if inv.status != "paid":
        raise HTTPException(status_code=409, detail="Only a paid invoice can be refunded")
    if amount > inv.total - inv.refunded:
        raise HTTPException(status_code=422, detail="That is more than what is left to refund")
    if db.scalar(select(Refund.id).where(Refund.invoice_id == inv.id, Refund.status == "sending")) is not None:
        raise HTTPException(status_code=409, detail="An earlier refund has no answer from Razorpay yet. Check your Razorpay dashboard before sending another.")
    package = db.scalar(select(ClientPackage).where(ClientPackage.invoice_id == inv.id).with_for_update())
    left = package.sessions - package.used if package is not None else 0
    taken = left  # everything still paid goes back, and so do all unused sessions
    if amount < inv.total - inv.refunded:
        if left and payload.sessions is None:
            raise HTTPException(status_code=422, detail=f"Say how many of the {left} unused sessions this refund is for")
        taken = payload.sessions or 0
        if taken > left:
            raise HTTPException(status_code=422, detail=f"Only {left} sessions are unused")
    if package is not None:
        package.sessions -= taken  # before the money moves, so they cannot be booked meanwhile
    row = Refund(practice_id=inv.practice_id, sessions=taken, invoice_id=inv.id, client_id=inv.client_id, therapist_user_id=user.id, amount=amount, method=payload.method,
                 reference=payload.reference, status="done", client_key=payload.key)
    db.add(row)
    if payload.method == "online":
        paid = db.scalar(select(OnlinePayment).where(OnlinePayment.invoice_id == inv.id, OnlinePayment.status == "paid", OnlinePayment.payment_ref == inv.reference))
        with system_privileges(db):
            gateway = gateway_for(db.get(Practice, inv.practice_id))
        if paid is None or paid.payment_ref is None or gateway is None:
            raise HTTPException(status_code=409, detail="This invoice was not paid online, so give the money back another way and record it here")
        row.status = "sending"
        db.commit()  # on record before the money moves; a crash or a lost answer can then never lead to a second refund
        try:
            reference = gateway.refund(paid.payment_ref, amount)
        except NoAnswer as exc:
            raise HTTPException(status_code=502, detail="Razorpay did not answer, so we do not know whether the refund went through. Check your Razorpay dashboard.") from exc
        except GatewayError as exc:
            row.status, row.client_key = "failed", f"failed-{row.id}"  # the same button may try again
            _return_sessions(db, row)
            db.commit()
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        row.status, row.reference = "done", reference
        inv = db.scalars(select(Invoice).where(Invoice.id == inv.id).with_for_update().execution_options(populate_existing=True)).one()
    inv.refunded += amount
    if inv.refunded >= inv.total:
        inv.status = "refunded"
    db.add(AuditLog(action="invoice.refund", actor_id=user.id, entity_type="invoice", entity_id=inv.id, details={"method": payload.method, "amount": amount}))
    notify_user(db, inv.client_id, "refund", f"/client/invoices/{inv.id}")
    db.commit()
    return _present(db, [inv])[0]


def _return_sessions(db: Session, row: Refund) -> None:
    """The refund did not happen, so the client keeps the sessions it was for."""
    package = db.scalar(select(ClientPackage).where(ClientPackage.invoice_id == row.invoice_id).with_for_update().execution_options(populate_existing=True))
    if package is not None:
        package.sessions += row.sessions
    row.sessions = 0


class RefundAnswerIn(BaseModel):
    went_through: bool


@router.post("/invoices/{invoice_id}/refund/resolve", response_model=InvoiceOut)
def resolve_refund(invoice_id: int, payload: RefundAnswerIn, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.therapist))) -> InvoiceOut:
    """The therapist looked in Razorpay and says what happened to a refund that never got an answer."""
    inv = _invoice(db, invoice_id, user)
    row = db.scalar(select(Refund).where(Refund.invoice_id == inv.id, Refund.status == "sending").with_for_update())
    if row is None:
        raise HTTPException(status_code=409, detail="No refund is waiting for an answer")
    row.status = "done" if payload.went_through else "failed"
    if not payload.went_through:
        _return_sessions(db, row)
    if payload.went_through:
        inv.refunded += row.amount
        inv.status = "refunded" if inv.refunded >= inv.total else inv.status
        notify_user(db, inv.client_id, "refund", f"/client/invoices/{inv.id}")
    db.add(AuditLog(action="invoice.refund_resolved", actor_id=user.id, entity_type="invoice", entity_id=inv.id, details={"went_through": payload.went_through}))
    db.commit()
    return _present(db, [inv])[0]


# ---------- the owner connects Razorpay ----------

class GatewayIn(BaseModel):
    key_id: str = Field(pattern=r"^rzp_(test|live)_[A-Za-z0-9]{8,40}$")
    key_secret: str = Field(min_length=8, max_length=100)
    webhook_secret: str = Field(min_length=8, max_length=100)


class GatewayOut(BaseModel):
    connected: bool
    key_ending: str | None = None
    live: bool = False
    webhook_url: str


def _gateway_out(practice: Practice) -> GatewayOut:
    keys = practice.gateway or {}
    return GatewayOut(connected=bool(keys), key_ending=str(keys["key_id"])[-4:] if keys else None, live=str(keys.get("key_id", "")).startswith("rzp_live_"),
                      webhook_url=f"{public_base()}/api/payments/razorpay/{practice.id}")


@router.get("/owner/practices/{practice_id}/gateway", response_model=GatewayOut)
def get_gateway(practice_id: int, db: Session = Depends(get_db), user: User = Depends(owner)) -> GatewayOut:
    return _gateway_out(_own_practice(db, practice_id, user))


@router.put("/owner/practices/{practice_id}/gateway", response_model=GatewayOut)
def connect_gateway(practice_id: int, payload: GatewayIn, db: Session = Depends(get_db), user: User = Depends(owner)) -> GatewayOut:
    row, keys = _own_practice(db, practice_id, user), payload.model_dump()
    if not _usable(keys):
        raise HTTPException(status_code=422, detail="This site only accepts Razorpay test keys at the moment (they start with rzp_test_)")
    try:
        Razorpay(keys).check_keys()
    except GatewayError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    row.gateway = keys
    db.add(AuditLog(action="practice.gateway_on", actor_id=user.id, entity_type="practice", entity_id=row.id, details={}))
    db.commit()
    return _gateway_out(row)


@router.delete("/owner/practices/{practice_id}/gateway", response_model=GatewayOut)
def disconnect_gateway(practice_id: int, db: Session = Depends(get_db), user: User = Depends(owner)) -> GatewayOut:
    row = _own_practice(db, practice_id, user)
    with system_privileges(db):  # owners cannot read single payments; this is only a count
        waiting = db.scalar(select(func.count(OnlinePayment.id)).where(OnlinePayment.practice_id == row.id, OnlinePayment.status == "open", OnlinePayment.expires_at > _now()))
    if waiting:
        raise HTTPException(status_code=409, detail="A client has a payment page open. Try again when it has been paid or has expired (at most a day).")
    row.gateway = None
    db.add(AuditLog(action="practice.gateway_off", actor_id=user.id, entity_type="practice", entity_id=row.id, details={}))
    db.commit()
    return _gateway_out(row)
