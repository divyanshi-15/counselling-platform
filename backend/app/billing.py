"""Session fees without a payment gateway. The practice adds its UPI ID; the client pays from their own UPI app (or in cash) and
says so; a person at the practice checks the money arrived and confirms it. Saarthi never touches the money and never marks an
invoice paid by itself. Practice owners see amounts and numbers, never who the client is or what the invoice says."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, cast
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth import require_roles, require_therapist_of_client
from backend.app.db import get_db, system_privileges
from backend.app.models import AuditLog, Booking, ClientPackage, Invoice, Practice, Refund, TherapistProfile, User, UserRole
from backend.app.notifications import notify_user
from backend.app.ratelimit import client_rate_limit

router = APIRouter(tags=["billing"])
IST = timezone(timedelta(hours=5, minutes=30))
Method = Literal["upi", "cash", "bank", "card", "other"]
Status = Literal["due", "reported", "paid", "void", "refunded"]


class BillingDetails(BaseModel):
    legal_name: str = Field(default="", max_length=120)
    address: str = Field(default="", max_length=300)
    upi_id: str = Field(default="", max_length=80, pattern=r"^$|^[A-Za-z0-9._-]{2,60}@[A-Za-z][A-Za-z0-9]{1,18}$")
    gstin: str = Field(default="", pattern=r"^$|^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]$")
    tax_percent: Decimal = Field(default=Decimal(0), ge=0, le=28, decimal_places=2)
    bank_details: str = Field(default="", max_length=300)  # companies pay by bank transfer; clients are never shown this
    invoice_on_booking: bool = False
    late_cancel_percent: int = Field(default=0, ge=0, le=100)  # 0: clients cannot cancel late themselves

    @field_validator("legal_name", "address", "upi_id", "gstin", "bank_details", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


class Issuer(BaseModel):
    name: str
    address: str = ""
    gstin: str = ""


class InvoiceOut(BaseModel):
    id: int
    number: str
    description: str
    therapist: str
    client: str
    client_id: int
    issuer: Issuer
    subtotal: int  # all amounts in paise
    tax_percent: float
    tax: int
    total: int
    status: Status
    method: str | None = None
    reference: str | None = None
    due_on: date | None = None
    created_at: datetime
    paid_at: datetime | None = None
    upi_id: str | None = None  # only while something is owed
    upi_link: str | None = None
    online: bool = False  # can be paid on the provider's page
    refunded: int = 0
    package_left: int | None = None  # unused sessions of the package this invoice paid for
    refund_unclear: bool = False  # a refund got no answer from the provider; only the therapist is told


class InvoicesOut(BaseModel):
    items: list[InvoiceOut]


class InvoiceIn(BaseModel):
    amount: Decimal = Field(gt=0, le=200_000, decimal_places=2)  # rupees, before tax
    description: str = Field(min_length=1, max_length=200)
    due_on: date | None = None
    key: str = Field(min_length=8, max_length=64)


class PaidByClientIn(BaseModel):
    reference: str = Field(min_length=4, max_length=40, pattern=r"^[A-Za-z0-9/-]+$")  # a transaction number, not a message


class ConfirmIn(BaseModel):
    method: Method
    reference: str | None = Field(default=None, max_length=40, pattern=r"^[A-Za-z0-9/-]*$")


class OwnerInvoice(BaseModel):
    number: str
    therapist: str
    total: int
    status: Status
    method: str | None = None
    reference: str | None = None
    created_at: datetime
    paid_at: datetime | None = None


class OwnerInvoicesOut(BaseModel):
    received_this_month: int
    outstanding: int
    to_confirm: int  # how many
    items: list[OwnerInvoice]


def _paise(rupees: Decimal) -> int:
    return int((rupees * 100).quantize(Decimal(1), ROUND_HALF_UP))


def create_invoice(db: Session, *, client_id: int, therapist: TherapistProfile, amount: Decimal, description: str, key: str, due_on: date | None = None,
                   booking_id: int | None = None) -> Invoice:
    """Must run with system privileges and in the caller's transaction. Locking the practice keeps numbers in order without gaps."""
    practice = db.execute(select(Practice).where(Practice.id == therapist.practice_id).with_for_update().execution_options(populate_existing=True)).scalar_one()
    already = db.scalar(select(Invoice).where(Invoice.therapist_user_id == therapist.user_id, Invoice.client_key == key))
    if already is not None:  # the same request again; asked after taking the lock, so two at once cannot both miss it
        return already
    details = BillingDetails.model_validate(practice.billing or {})
    subtotal = _paise(amount)
    tax = int((Decimal(subtotal) * details.tax_percent / 100).quantize(Decimal(1), ROUND_HALF_UP))
    practice.last_invoice += 1
    row = Invoice(
        practice_id=practice.id, client_id=client_id, therapist_user_id=therapist.user_id, booking_id=booking_id, number=f"S{practice.id}-{practice.last_invoice:05d}",
        description=description, subtotal=subtotal, tax=tax, total=subtotal + tax, tax_percent=details.tax_percent, due_on=due_on, client_key=key, status="due",
        issuer={"name": details.legal_name or practice.name, "address": details.address or practice.address or "", "gstin": details.gstin})
    db.add(row)
    db.flush()
    notify_user(db, client_id, "invoice", f"/client/invoices/{row.id}")
    return row


def invoice_for_booking(db: Session, booking: Booking, therapist: TherapistProfile, starts_at: datetime) -> None:
    with system_privileges(db):
        practice = db.get(Practice, therapist.practice_id)
        if practice is None or not (practice.billing or {}).get("invoice_on_booking") or not therapist.fee:
            return
        day = starts_at.astimezone(IST)
        create_invoice(db, client_id=booking.client_id, therapist=therapist, amount=Decimal(therapist.fee), key=f"booking-{booking.id}", booking_id=booking.id,
                       due_on=day.date(), description="Session")


def late_fee(db: Session, booking: Booking, therapist: TherapistProfile) -> int | None:
    """What cancelling now would cost the client, in paise with tax. None: the practice has no such rule, or no fee to base it on.
    0: nothing is owed now, because the session came from a package or an employer's programme, or was already paid."""
    with system_privileges(db):
        practice = db.get(Practice, therapist.practice_id)
        details = BillingDetails.model_validate((practice.billing if practice else None) or {})
        if not details.late_cancel_percent:
            return None
        inv = db.scalar(select(Invoice).where(Invoice.booking_id == booking.id, Invoice.status != "void"))
    if booking.client_package_id is not None or booking.programme_id is not None or (inv is not None and inv.status != "due"):
        return 0
    base = inv.subtotal if inv is not None else (therapist.fee or 0) * 100
    if not base:
        return None
    share = _share(base, details)
    return share + int((Decimal(share) * details.tax_percent / 100).quantize(Decimal(1), ROUND_HALF_UP))


def _share(base: int, details: BillingDetails) -> int:
    return max(100, int((Decimal(base) * details.late_cancel_percent / 100).quantize(Decimal(1), ROUND_HALF_UP)))


def charge_late_cancellation(db: Session, booking: Booking, therapist: TherapistProfile) -> None:
    """Replace the session's invoice with the smaller late fee. Money already paid stays: the therapist refunds what they choose to."""
    if not late_fee(db, booking, therapist):
        return
    with system_privileges(db):
        practice = db.get_one(Practice, therapist.practice_id)
        inv = db.scalar(select(Invoice).where(Invoice.booking_id == booking.id, Invoice.status == "due"))
        base = inv.subtotal if inv is not None else (therapist.fee or 0) * 100
        void_for_booking(db, booking.id)
        create_invoice(db, client_id=booking.client_id, therapist=therapist, amount=Decimal(_share(base, BillingDetails.model_validate(practice.billing))) / 100,
                       description="Late cancellation", key=f"late-{booking.id}", due_on=datetime.now(IST).date())


def void_for_booking(db: Session, booking_id: int) -> None:
    """A cancelled session is no longer owed. Money already sent stays on record for the practice to sort out."""
    with system_privileges(db):
        # wait for a payment that is being recorded right now: money that arrived is never voided
        row = db.scalar(select(Invoice).where(Invoice.booking_id == booking_id, Invoice.status != "void").order_by(Invoice.id.desc()).limit(1)
                        .with_for_update().execution_options(populate_existing=True))
        if row is not None and row.status == "due":
            row.status, row.voided_at = "void", datetime.now(timezone.utc)
            db.flush()  # written while still trusted: a client cancelling may not change invoices


def _present(db: Session, rows: Sequence[Invoice]) -> list[InvoiceOut]:
    viewer = (db.info.get("rls") or {}).get("role")
    from backend.app.gateway import gateway_for

    with system_privileges(db):  # names of the two people on the invoice, and where to pay
        people = {i: n or "" for i, n in db.execute(select(User.id, User.name).where(User.id.in_({r.client_id for r in rows} | {r.therapist_user_id for r in rows})))}
        practices = db.scalars(select(Practice).where(Practice.id.in_({r.practice_id for r in rows}))).all()
        upi, online = {p.id: (p.billing or {}).get("upi_id", "") for p in practices}, {p.id for p in practices if gateway_for(p) is not None}
        unclear = set(db.scalars(select(Refund.invoice_id).where(Refund.invoice_id.in_({r.id for r in rows}), Refund.status == "sending"))) if viewer != "client" else set()
        left = {i: n for i, n in db.execute(select(ClientPackage.invoice_id, ClientPackage.sessions - ClientPackage.used).where(ClientPackage.invoice_id.in_({r.id for r in rows})))}
    out = []
    for r in rows:
        address = upi.get(r.practice_id or 0) if r.status == "due" else None
        link = (f"upi://pay?pa={quote(address, safe='@')}&pn={quote(str(r.issuer['name']))}&am={r.total / 100:.2f}&cu=INR&tn={quote(r.number)}" if address else None)
        out.append(InvoiceOut(
            id=r.id, number=r.number, description=r.description, therapist=people.get(r.therapist_user_id, ""), client=people.get(r.client_id, ""), client_id=r.client_id,
            issuer=Issuer.model_validate(r.issuer), subtotal=r.subtotal, tax_percent=float(r.tax_percent), tax=r.tax, total=r.total, status=cast(Status, r.status), method=r.method,
            reference=r.reference, due_on=r.due_on, created_at=r.created_at, paid_at=r.paid_at, upi_id=address or None, upi_link=link,
            online=r.status == "due" and r.practice_id in online, refunded=r.refunded, package_left=left.get(r.id), refund_unclear=r.id in unclear))
    return out


def _profile(db: Session, user: User) -> TherapistProfile:
    row = db.scalar(select(TherapistProfile).where(TherapistProfile.user_id == user.id))
    if row is None or row.practice_id is None:
        raise HTTPException(status_code=409, detail="Join a practice before sending invoices")
    if row.left_practice_at is not None:  # the invoice would carry the practice's name, tax number and bank details
        raise HTTPException(status_code=409, detail="You have left this practice, so you can no longer send invoices in its name")
    return row


def _invoice(db: Session, invoice_id: int, user: User) -> Invoice:
    """The client or the therapist on it; anyone else is told it does not exist."""
    mine = Invoice.client_id if user.role == UserRole.client else Invoice.therapist_user_id
    q = select(Invoice).where(Invoice.id == invoice_id, mine == user.id)
    row = db.scalar(q if user.role == UserRole.client else q.with_for_update())  # a client's rows are read-only to them
    if row is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return row


# ---- client ----

@router.get("/client/invoices", dependencies=[Depends(client_rate_limit)], response_model=InvoicesOut)
def my_invoices(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> InvoicesOut:
    return InvoicesOut(items=_present(db, db.scalars(select(Invoice).where(Invoice.client_id == user.id, Invoice.status != "void").order_by(Invoice.id.desc())).all()))


@router.get("/invoices/{invoice_id}", response_model=InvoiceOut)
def one_invoice(invoice_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client, UserRole.therapist))) -> InvoiceOut:
    return _present(db, [_invoice(db, invoice_id, user)])[0]


@router.post("/invoices/{invoice_id}/paid", dependencies=[Depends(client_rate_limit)], response_model=InvoiceOut)
def client_says_paid(invoice_id: int, payload: PaidByClientIn, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> InvoiceOut:
    """The client's word that they paid. The invoice waits for the therapist to confirm."""
    _invoice(db, invoice_id, user)
    with system_privileges(db):  # clients cannot write invoices; only these three fields change here
        row = db.scalars(select(Invoice).where(Invoice.id == invoice_id).with_for_update().execution_options(populate_existing=True)).one()
        if row.status not in ("due", "reported"):
            raise HTTPException(status_code=409, detail="This invoice is already settled")
        row.status, row.reference, row.reported_at = "reported", payload.reference, datetime.now(timezone.utc)
        notify_user(db, row.therapist_user_id, "payment_reported", "/therapist/payments")
        db.commit()
    return _present(db, [row])[0]


# ---- therapist ----

@router.get("/therapists/me/invoices", response_model=InvoicesOut)
def therapist_invoices(client_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.therapist))) -> InvoicesOut:
    q = select(Invoice).where(Invoice.therapist_user_id == user.id)
    if client_id is not None:
        q = q.where(Invoice.client_id == client_id)
    return InvoicesOut(items=_present(db, db.scalars(q.order_by(Invoice.id.desc()).limit(200)).all()))


@router.post("/clients/{client_id}/invoices", response_model=InvoiceOut)
def send_invoice(client_id: int, payload: InvoiceIn, db: Session = Depends(get_db), user: User = Depends(require_therapist_of_client)) -> InvoiceOut:
    profile = _profile(db, user)
    with system_privileges(db):
        row = create_invoice(db, client_id=client_id, therapist=profile, amount=payload.amount, description=payload.description.strip(), key=payload.key,
                             due_on=payload.due_on)
        db.commit()
    return _present(db, [row])[0]


@router.post("/invoices/{invoice_id}/confirm", response_model=InvoiceOut)
def confirm_payment(invoice_id: int, payload: ConfirmIn, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.therapist))) -> InvoiceOut:
    row = _invoice(db, invoice_id, user)
    if row.status in ("void", "refunded"):
        raise HTTPException(status_code=409, detail="This invoice was cancelled" if row.status == "void" else "This invoice was refunded")
    if row.status != "paid":
        row.status, row.method, row.paid_at = "paid", payload.method, datetime.now(timezone.utc)
        row.reference = payload.reference or row.reference
        db.add(AuditLog(action="invoice.paid", actor_id=user.id, entity_type="invoice", entity_id=row.id, details={"method": payload.method}))
        notify_user(db, row.client_id, "payment_confirmed", f"/client/invoices/{row.id}")
        db.commit()
    return _present(db, [row])[0]


@router.post("/invoices/{invoice_id}/void", response_model=InvoiceOut)
def cancel_invoice(invoice_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.therapist))) -> InvoiceOut:
    row = _invoice(db, invoice_id, user)
    if row.status in ("paid", "refunded"):
        raise HTTPException(status_code=409, detail="A paid invoice stays on record")
    if row.status != "void":
        row.status, row.voided_at = "void", datetime.now(timezone.utc)
        db.add(AuditLog(action="invoice.void", actor_id=user.id, entity_type="invoice", entity_id=row.id, details={}))
        db.commit()
    return _present(db, [row])[0]


# ---- practice owner ----

def _own_practice(db: Session, practice_id: int, user: User) -> Practice:
    row = db.get(Practice, practice_id)
    if row is None or row.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    return row


owner = require_roles(UserRole.practice_owner)


@router.get("/owner/practices/{practice_id}/billing", response_model=BillingDetails)
def get_billing(practice_id: int, db: Session = Depends(get_db), user: User = Depends(owner)) -> BillingDetails:
    return BillingDetails.model_validate(_own_practice(db, practice_id, user).billing or {})


@router.put("/owner/practices/{practice_id}/billing", response_model=BillingDetails)
def set_billing(practice_id: int, payload: BillingDetails, db: Session = Depends(get_db), user: User = Depends(owner)) -> BillingDetails:
    if payload.tax_percent and not payload.gstin:
        raise HTTPException(status_code=422, detail="Add your GSTIN before charging GST")
    row = _own_practice(db, practice_id, user)
    before = (row.billing or {}).get("upi_id", "")
    row.billing = payload.model_dump(mode="json")
    db.add(AuditLog(action="practice.billing", actor_id=user.id, entity_type="practice", entity_id=row.id, details={"upi_changed": before != payload.upi_id}))
    db.commit()
    return payload


@router.get("/owner/practices/{practice_id}/invoices", response_model=OwnerInvoicesOut)
def owner_invoices(practice_id: int, db: Session = Depends(get_db), user: User = Depends(owner)) -> OwnerInvoicesOut:
    _own_practice(db, practice_id, user)
    month = datetime.now(IST).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    with system_privileges(db):  # owners cannot read invoices themselves; this returns no client and no description
        here = Invoice.practice_id == practice_id
        received = db.scalar(select(func.coalesce(func.sum(Invoice.total), 0)).where(here, Invoice.status.in_(("paid", "refunded")), Invoice.paid_at >= month)) or 0
        received -= db.scalar(select(func.coalesce(func.sum(Refund.amount), 0)).where(Refund.practice_id == practice_id, Refund.status == "done", Refund.created_at >= month)) or 0
        owed = db.scalar(select(func.coalesce(func.sum(Invoice.total), 0)).where(here, Invoice.status.in_(("due", "reported")))) or 0
        waiting = db.scalar(select(func.count(Invoice.id)).where(here, Invoice.status == "reported")) or 0
        rows = db.execute(select(Invoice, User.name).join(User, User.id == Invoice.therapist_user_id).where(here).order_by(Invoice.id.desc()).limit(200)).all()
        items = [OwnerInvoice(number=r.number, therapist=name or "", total=r.total, status=cast(Status, r.status), method=r.method, reference=r.reference,
                              created_at=r.created_at, paid_at=r.paid_at) for r, name in rows]
    return OwnerInvoicesOut(received_this_month=received, outstanding=owed, to_confirm=waiting, items=items)
