"""Invoices a practice sends to a company for its programme, and how the company pays.

An invoice covers finished months only. A month in which fewer than five people came is held and billed together with the
next ones, so the amounts give nobody away; what is left when the programme is over goes on the last invoice as it is. The company opens its
invoice from a private link, pays the practice directly by UPI or bank transfer and leaves a reference; the owner checks
that the money arrived. Saarthi never touches the money."""
from __future__ import annotations

import hashlib
import secrets
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, cast
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.billing import BillingDetails, ConfirmIn, Issuer, PaidByClientIn, _own_practice
from backend.app.db import get_db, system_privileges
from backend.app.models import AuditLog, AvailabilitySlot, Booking, Practice, Programme, ProgrammeInvoice, User
from backend.app.notifications import notify_user
from backend.app.programmes import Period, ReportTokenIn, _mine, _today, _visits, owner, periods
from backend.app.ratelimit import invite_rate_limit
from backend.app.schemas import BaseModel
from backend.app.signin import public_base

router = APIRouter(tags=["programmes"])
PAY_WITHIN_DAYS = 30
InvoiceStatus = Literal["due", "reported", "paid", "void"]


class BillTo(BaseModel):
    company: str
    address: str = ""
    gstin: str = ""


class BillIn(BaseModel):
    address: str = Field(default="", max_length=300)
    gstin: str = Field(default="", pattern=r"^$|^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]$")

    @field_validator("address", "gstin", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


class ProgrammeInvoiceOut(BaseModel):
    id: int
    number: str
    first_month: str
    last_month: str
    sessions: int
    total: int  # paise
    status: InvoiceStatus
    method: str | None = None
    reference: str | None = None
    due_on: date
    created_at: datetime
    paid_at: datetime | None = None
    link: str
    can_cancel: bool


class ToBill(BaseModel):
    first_month: str
    last_month: str
    sessions: int
    amount: int  # before tax


class ProgrammeBillingOut(BaseModel):
    ready: ToBill | None
    held: int  # sessions of finished months that wait until five people have come
    address: str  # as on the last invoice
    gstin: str
    items: list[ProgrammeInvoiceOut]


class CompanyInvoiceOut(BaseModel):
    number: str
    issuer: Issuer
    bill_to: BillTo
    first_month: str
    last_month: str
    sessions: int
    price: int
    subtotal: int
    tax_percent: float
    tax: int
    total: int
    status: InvoiceStatus
    reference: str | None = None
    due_on: date
    created_at: datetime
    paid_at: datetime | None = None
    upi_id: str | None = None  # how to pay, only while something is owed
    upi_link: str | None = None
    bank_details: str | None = None


class CompanyPaidIn(PaidByClientIn, ReportTokenIn):
    pass


def _over(db: Session, p: Programme, this_month: str) -> bool:
    """Nothing more can come: closed or past its end, with no session this month or later. Ask with system privileges."""
    if p.closed_at is None and p.ends_on >= _today():
        return False
    month = func.to_char(func.timezone("Asia/Kolkata", AvailabilitySlot.starts_at), "YYYY-MM")
    return db.scalar(select(Booking.id).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id).where(Booking.programme_id == p.id, month >= this_month).limit(1)) is None


def _state(db: Session, p: Programme) -> tuple[Period | None, int, list[ProgrammeInvoice]]:
    """What can be billed now, how many sessions are held, and the invoices so far, newest first."""
    invoices = list(db.scalars(select(ProgrammeInvoice).where(ProgrammeInvoice.programme_id == p.id).order_by(ProgrammeInvoice.id.desc())))
    billed_to = max((i.last_month for i in invoices if i.status != "void"), default="")
    this_month = _today().strftime("%Y-%m")
    with system_privileges(db):  # counts only leave this block
        done, rest = periods([v for v in _visits(db, p.id) if billed_to < v[0] < this_month])
        if rest is not None and _over(db, p, this_month):
            done, rest = [*done, rest], None
    ready = Period(done[0].first, done[-1].last, sum(d.sessions for d in done)) if done else None
    return ready, rest.sessions if rest else 0, invoices


def _out(db: Session, p: Programme, practice: Practice) -> ProgrammeBillingOut:
    ready, held, rows = _state(db, p)
    live = next((r.id for r in rows if r.status != "void"), None)
    last = BillTo.model_validate(rows[0].bill_to) if rows else BillTo(company=p.company)
    return ProgrammeBillingOut(
        ready=ToBill(first_month=ready.first, last_month=ready.last, sessions=ready.sessions, amount=ready.sessions * p.price) if ready and p.price else None, held=held,
        address=last.address, gstin=last.gstin, items=[ProgrammeInvoiceOut(
            id=r.id, number=r.number, first_month=r.first_month, last_month=r.last_month, sessions=r.sessions, total=r.total, status=cast(InvoiceStatus, r.status), method=r.method,
            reference=r.reference, due_on=r.due_on, created_at=r.created_at, paid_at=r.paid_at, link=f"{public_base(practice)}/company-invoice#token={r.token}",
            can_cancel=r.id == live and r.status == "due") for r in rows])


# ---------- owner ----------

@router.get("/owner/programmes/{programme_id}/invoices", response_model=ProgrammeBillingOut)
def programme_invoices(programme_id: int, db: Session = Depends(get_db), user: User = Depends(owner)) -> ProgrammeBillingOut:
    return _out(db, *_mine(db, programme_id, user))


@router.post("/owner/programmes/{programme_id}/invoices", response_model=ProgrammeBillingOut)
def bill_company(programme_id: int, payload: BillIn, db: Session = Depends(get_db), user: User = Depends(owner)) -> ProgrammeBillingOut:
    p, practice = _mine(db, programme_id, user)
    # the same lock and the same numbers as client invoices; it also makes a second click wait and then find nothing to bill
    practice = db.execute(select(Practice).where(Practice.id == practice.id).with_for_update().execution_options(populate_existing=True)).scalar_one()
    ready, _, _ = _state(db, p)
    if ready is None or not p.price:
        raise HTTPException(status_code=409, detail="There is nothing to bill yet. A month can be billed once it is over and at least five people have come.")
    details = BillingDetails.model_validate(practice.billing or {})
    subtotal = ready.sessions * p.price
    tax = int((Decimal(subtotal) * details.tax_percent / 100).quantize(Decimal(1), ROUND_HALF_UP))
    practice.last_invoice += 1
    token = secrets.token_urlsafe(32)
    row = ProgrammeInvoice(
        practice_id=practice.id, programme_id=p.id, number=f"S{practice.id}-{practice.last_invoice:05d}", first_month=ready.first, last_month=ready.last, sessions=ready.sessions, price=p.price,
        subtotal=subtotal, tax_percent=details.tax_percent, tax=tax, total=subtotal + tax, status="due", due_on=_today() + timedelta(days=PAY_WITHIN_DAYS), token=token,
        token_hash=hashlib.sha256(token.encode()).hexdigest(), bill_to=BillTo(company=p.company, address=payload.address, gstin=payload.gstin).model_dump(),
        issuer={"name": details.legal_name or practice.name, "address": details.address or practice.address or "", "gstin": details.gstin})
    db.add(row)
    db.flush()
    db.add(AuditLog(action="programme.invoice", actor_id=user.id, entity_type="programme_invoice", entity_id=row.id, details={"total": row.total}))
    db.commit()
    return _out(db, p, practice)


def _own_invoice(db: Session, invoice_id: int, user: User) -> tuple[ProgrammeInvoice, Programme, Practice]:
    row = db.scalar(select(ProgrammeInvoice).join(Practice, Practice.id == ProgrammeInvoice.practice_id).where(ProgrammeInvoice.id == invoice_id, Practice.owner_id == user.id)
                    .with_for_update(of=ProgrammeInvoice))
    if row is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return row, db.get_one(Programme, row.programme_id), _own_practice(db, row.practice_id, user)


@router.post("/owner/programme-invoices/{invoice_id}/paid", response_model=ProgrammeBillingOut)
def company_money_arrived(invoice_id: int, payload: ConfirmIn, db: Session = Depends(get_db), user: User = Depends(owner)) -> ProgrammeBillingOut:
    row, p, practice = _own_invoice(db, invoice_id, user)
    if row.status == "void":
        raise HTTPException(status_code=409, detail="This invoice was cancelled")
    if row.status != "paid":
        row.status, row.method, row.paid_at, row.reference = "paid", payload.method, datetime.now(timezone.utc), payload.reference or row.reference
        db.add(AuditLog(action="programme.invoice_paid", actor_id=user.id, entity_type="programme_invoice", entity_id=row.id, details={"method": payload.method}))
        db.commit()
    return _out(db, p, practice)


@router.post("/owner/programme-invoices/{invoice_id}/cancel", response_model=ProgrammeBillingOut)
def cancel_company_invoice(invoice_id: int, db: Session = Depends(get_db), user: User = Depends(owner)) -> ProgrammeBillingOut:
    """Its months can be billed again. Only the newest one, so no month is ever left out between two invoices."""
    row, p, practice = _own_invoice(db, invoice_id, user)
    if row.status != "void":
        newer = db.scalar(select(ProgrammeInvoice.id).where(ProgrammeInvoice.programme_id == p.id, ProgrammeInvoice.id > row.id, ProgrammeInvoice.status != "void").limit(1))
        if row.status != "due" or newer is not None:
            raise HTTPException(status_code=409, detail="Only the newest invoice can be cancelled, and only while nothing was paid")
        row.status = "void"
        db.add(AuditLog(action="programme.invoice_cancel", actor_id=user.id, entity_type="programme_invoice", entity_id=row.id, details={}))
        db.commit()
    return _out(db, p, practice)


# ---------- the company, from its private link ----------

def _by_token(db: Session, token: str) -> ProgrammeInvoice:
    row = db.scalar(select(ProgrammeInvoice).where(ProgrammeInvoice.token_hash == hashlib.sha256(token.encode()).hexdigest()).with_for_update())
    if row is None:
        raise HTTPException(status_code=404, detail="This link does not work. Ask the practice to send it again.")
    return row


def _company_view(db: Session, row: ProgrammeInvoice) -> CompanyInvoiceOut:
    details = BillingDetails.model_validate(db.get_one(Practice, row.practice_id).billing or {}) if row.status == "due" else BillingDetails()
    link = (f"upi://pay?pa={quote(details.upi_id, safe='@')}&pn={quote(str(row.issuer['name']))}&am={row.total / 100:.2f}&cu=INR&tn={quote(row.number)}" if details.upi_id else None)
    return CompanyInvoiceOut(
        number=row.number, issuer=Issuer.model_validate(row.issuer), bill_to=BillTo.model_validate(row.bill_to), first_month=row.first_month, last_month=row.last_month, sessions=row.sessions,
        price=row.price, subtotal=row.subtotal, tax_percent=float(row.tax_percent), tax=row.tax, total=row.total, status=cast(InvoiceStatus, row.status), reference=row.reference,
        due_on=row.due_on, created_at=row.created_at, paid_at=row.paid_at, upi_id=details.upi_id or None, upi_link=link, bank_details=details.bank_details or None)


@router.post("/company-invoice", dependencies=[Depends(invite_rate_limit)], response_model=CompanyInvoiceOut)
def company_invoice(payload: ReportTokenIn, db: Session = Depends(get_db)) -> CompanyInvoiceOut:
    with system_privileges(db):  # holding the link is the permission
        return _company_view(db, _by_token(db, payload.token))


@router.post("/company-invoice/paid", dependencies=[Depends(invite_rate_limit)], response_model=CompanyInvoiceOut)
def company_says_paid(payload: CompanyPaidIn, db: Session = Depends(get_db)) -> CompanyInvoiceOut:
    with system_privileges(db):
        row = _by_token(db, payload.token)
        if row.status not in ("due", "reported"):
            raise HTTPException(status_code=409, detail="This invoice is already settled")
        row.status, row.reference = "reported", payload.reference
        notify_user(db, db.get_one(Practice, row.practice_id).owner_id, "company_paid", "/owner/companies")
        db.commit()
        return _company_view(db, row)
