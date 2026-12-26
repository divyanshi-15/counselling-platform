"""The front desk: a receptionist sees who comes when and what is owed, books, moves and cancels for clients, and records
payments taken at the desk. Nothing clinical: no notes, scores, messages, intake answers, or what an invoice is for.

The database lets this role read nothing by itself. Every route first finds the one practice the person works at, then
works with system privileges on that practice's rows only."""
from __future__ import annotations

import hashlib
import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import EmailStr, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from backend.app import outbox
from backend.app.accounts import _signed_in
from backend.app.auth import hash_password, require_roles
from backend.app.billing import IST, ConfirmIn, Status, _own_practice, owner
from backend.app.bookings import CANCELLED, _lock_booking, end_booking, make_booking, move_booking, slot_is_busy, slot_is_taken
from backend.app.db import get_db, system_privileges
from backend.app.models import AuditLog, AvailabilitySlot, Booking, Invoice, Practice, PracticeStaff, TherapistProfile, User, UserRole
from backend.app.notifications import notify_user
from backend.app.ratelimit import client_rate_limit, count_hit, invite_rate_limit
from backend.app.schemas import BaseModel, BookingChangeOut, BookingOut
from backend.app.signin import public_base

router = APIRouter(tags=["front desk"])
desk_only = require_roles(UserRole.front_desk)
INVITE_DAYS = 7
MOST_STAFF = 10


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------- the owner's side ----------

class StaffOut(BaseModel):
    id: int
    email: str
    name: str | None = None
    status: Literal["invited", "active", "expired"]


class StaffList(BaseModel):
    items: list[StaffOut]


class StaffIn(BaseModel):
    email: EmailStr


class StaffInvited(BaseModel):
    link: str  # shown once
    email_status: str


def _staff(db: Session, practice_id: int) -> StaffList:
    rows = db.execute(select(PracticeStaff, User.name).outerjoin(User, User.id == PracticeStaff.user_id)
                      .where(PracticeStaff.practice_id == practice_id, PracticeStaff.status != "removed").order_by(PracticeStaff.id)).all()
    return StaffList(items=[StaffOut(id=s.id, email=s.email, name=name, status=cast(Literal["invited", "active", "expired"], "expired" if s.status == "invited" and s.expires_at <= _now() else s.status))
                            for s, name in rows])


@router.get("/owner/practices/{practice_id}/front-desk", response_model=StaffList)
def list_staff(practice_id: int, db: Session = Depends(get_db), user: User = Depends(owner)) -> StaffList:
    _own_practice(db, practice_id, user)
    return _staff(db, practice_id)


@router.post("/owner/practices/{practice_id}/front-desk", response_model=StaffInvited)
def invite_staff(practice_id: int, payload: StaffIn, db: Session = Depends(get_db), user: User = Depends(owner)) -> StaffInvited:
    """Inviting the same address again makes a new link; the old one stops working."""
    practice, email = _own_practice(db, practice_id, user), payload.email.lower()
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(status_code=409, detail="That address cannot be used for a front desk account. Please use another one, such as a practice address.")
    live = db.scalars(select(PracticeStaff).where(PracticeStaff.practice_id == practice.id, PracticeStaff.status != "removed").with_for_update()).all()
    row = next((s for s in live if s.email == email), None)
    if row is None and len(live) >= MOST_STAFF:
        raise HTTPException(status_code=409, detail=f"A practice can have up to {MOST_STAFF} people at the front desk")
    if not count_hit("invited", _sha(email)[:16], 3, 86400) or not count_hit("desk_invites", str(user.id), 20, 86400):
        raise HTTPException(status_code=429, detail="That is a lot of invitations for one day. Please try again tomorrow.")
    token = secrets.token_urlsafe(32)
    if row is None:
        row = PracticeStaff(practice_id=practice.id, email=email, status="invited", expires_at=_now())
        db.add(row)
    row.token_hash, row.expires_at = _sha(token), _now() + timedelta(days=INVITE_DAYS)
    link = f"{public_base()}/front-desk#token={token}"  # fragment: never sent to a server or written to access logs
    try:
        db.flush()
        db.add(AuditLog(action="practice.desk_invite", actor_id=user.id, entity_type="practice", entity_id=practice.id, details={"staff_id": row.id}))
        event = outbox.add(db, "email", f"desk-invite:{_sha(token)[:32]}", {
            "to": email, "subject": f"{practice.name} invited you to its front desk on Saarthi",
            "body": f"Use this link to create your account:\n{link}\n\nIt works once and expires in {INVITE_DAYS} days. If you were not expecting this, ignore this email.\n"})
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="This person was just invited. Reload the page.") from exc
    return StaffInvited(link=link, email_status=outbox.email_status(outbox.dispatch(event.id)))


@router.delete("/owner/practices/{practice_id}/front-desk/{staff_id}", status_code=204, response_class=Response)
def remove_staff(practice_id: int, staff_id: int, db: Session = Depends(get_db), user: User = Depends(owner)) -> Response:
    """Access ends with this request: every signed-in device is out, and the account opens nothing any more."""
    _own_practice(db, practice_id, user)
    row = db.scalar(select(PracticeStaff).where(PracticeStaff.id == staff_id, PracticeStaff.practice_id == practice_id, PracticeStaff.status != "removed").with_for_update())
    if row is None:
        raise HTTPException(status_code=404, detail="Nobody like this at your front desk")
    row.status, row.token_hash = "removed", None
    account = db.get(User, row.user_id) if row.user_id else None
    if account is not None:
        account.token_version += 1
    db.add(AuditLog(action="practice.desk_remove", actor_id=user.id, entity_type="practice", entity_id=practice_id, details={"staff_id": row.id}))
    db.commit()
    return Response(status_code=204)


# ---------- joining ----------

class TokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=100)


class DeskInvitation(BaseModel):
    practice: str
    email: str


class JoinIn(TokenIn):
    name: str = Field(min_length=1, max_length=150, pattern=r"\S")
    password: str = Field(min_length=8, max_length=200)


def _invitation(db: Session, token: str, *, lock: bool = False) -> tuple[PracticeStaff, Practice]:
    q = select(PracticeStaff, Practice).join(Practice, Practice.id == PracticeStaff.practice_id).where(PracticeStaff.token_hash == _sha(token), PracticeStaff.status == "invited",
                                                                                                       PracticeStaff.expires_at > _now())
    row = db.execute(q.with_for_update(of=PracticeStaff) if lock else q).first()
    if row is None:
        raise HTTPException(status_code=410, detail="This link has expired or was already used. Ask the practice for a new one.")
    return row[0], row[1]


@router.post("/desk/invitation", dependencies=[Depends(invite_rate_limit)], response_model=DeskInvitation)
def see_invitation(payload: TokenIn, db: Session = Depends(get_db)) -> DeskInvitation:
    with system_privileges(db):  # holding the link is the permission
        row, practice = _invitation(db, payload.token)
        return DeskInvitation(practice=practice.name, email=row.email)


@router.post("/desk/invitation/accept", dependencies=[Depends(invite_rate_limit)])
def accept_invitation(payload: JoinIn, request: Request, db: Session = Depends(get_db)) -> Response:
    with system_privileges(db):
        row, practice = _invitation(db, payload.token, lock=True)
        account = User(email=row.email, password_hash=hash_password(payload.password), role=UserRole.front_desk, language="en", name=payload.name.strip())
        db.add(account)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(status_code=409, detail="This address already has an account. Ask the practice to invite another address.") from exc
        row.status, row.user_id, row.token_hash = "active", account.id, None
        db.add(AuditLog(action="practice.desk_join", actor_id=account.id, entity_type="practice", entity_id=practice.id, details={"staff_id": row.id}))
        db.commit()
    return _signed_in(request, account)


# ---------- at the desk ----------

@dataclass(frozen=True)
class Desk:
    db: Session
    user: User
    practice: Practice


def at_desk(db: Session = Depends(get_db), user: User = Depends(desk_only)) -> Iterator[Desk]:
    with system_privileges(db):
        practice = db.scalar(select(Practice).join(PracticeStaff, PracticeStaff.practice_id == Practice.id).where(PracticeStaff.user_id == user.id, PracticeStaff.status == "active"))
        if practice is None:
            raise HTTPException(status_code=403, detail="You are no longer at this practice's front desk")
        yield Desk(db, user, practice)


class DeskTherapist(BaseModel):
    id: int
    name: str


class DeskSession(BaseModel):
    id: int
    starts_at: datetime
    ends_at: datetime
    therapist_id: int
    therapist: str
    client_id: int
    client: str
    status: str
    can_change: bool
    money: Literal["paid", "due", "reported", "refunded", "covered", "none"]  # covered: a package or an employer pays
    invoice_id: int | None = None
    amount: int | None = None  # paise


class DeskDay(BaseModel):
    practice: str
    practice_link: str
    therapists: list[DeskTherapist]
    sessions: list[DeskSession]


class DeskSlot(BaseModel):
    id: int
    starts_at: datetime
    ends_at: datetime


class DeskSlots(BaseModel):
    items: list[DeskSlot]


class DeskClient(BaseModel):
    id: int
    name: str
    email: str


class DeskClients(BaseModel):
    items: list[DeskClient]


class DeskBookingIn(BaseModel):
    client_id: int
    availability_slot_id: int


class DeskMoveIn(BaseModel):
    availability_slot_id: int


class DeskInvoice(BaseModel):
    id: int
    number: str
    client: str
    therapist: str
    total: int
    status: Status
    method: str | None = None
    reference: str | None = None
    due_on: date | None = None
    created_at: datetime
    paid_at: datetime | None = None


class DeskInvoices(BaseModel):
    items: list[DeskInvoice]


def _therapists(d: Desk) -> list[DeskTherapist]:
    return [DeskTherapist(id=i, name=n or "") for i, n in d.db.execute(select(TherapistProfile.id, User.name).join(User, User.id == TherapistProfile.user_id).where(
        TherapistProfile.practice_id == d.practice.id, TherapistProfile.verified.is_(True), TherapistProfile.left_practice_at.is_(None)).order_by(User.name))]


@router.get("/desk/day", response_model=DeskDay, dependencies=[Depends(client_rate_limit)])
def desk_day(day: date | None = None, d: Desk = Depends(at_desk)) -> DeskDay:
    start = datetime.combine(day or datetime.now(IST).date(), time(), tzinfo=IST)
    client = aliased(User)
    rows = d.db.execute(select(Booking, AvailabilitySlot, User.name, client.name, Invoice).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id)
                        .join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id).join(User, User.id == TherapistProfile.user_id).join(client, client.id == Booking.client_id)
                        .outerjoin(Invoice, (Invoice.booking_id == Booking.id) & (Invoice.status != "void"))
                        .where(Booking.practice_id == d.practice.id, AvailabilitySlot.starts_at >= start, AvailabilitySlot.starts_at < start + timedelta(days=1))
                        .order_by(AvailabilitySlot.starts_at, Booking.id)).all()

    def one(b: Booking, s: AvailabilitySlot, therapist: str | None, who: str | None, inv: Invoice | None) -> DeskSession:
        money = inv.status if inv is not None else "covered" if b.client_package_id is not None or b.programme_id is not None else "none"
        return DeskSession(id=b.id, starts_at=s.starts_at, ends_at=s.ends_at, therapist_id=s.therapist_id, therapist=therapist or "", client_id=b.client_id, client=who or "", status=b.status,
                           can_change=b.status != CANCELLED and s.starts_at > _now(), money=money, invoice_id=inv.id if inv else None, amount=inv.total if inv else None)  # type: ignore[arg-type]

    return DeskDay(practice=d.practice.name, practice_link=f"{public_base(d.practice)}/p/{d.practice.slug}", therapists=_therapists(d), sessions=[one(*r) for r in rows])


@router.get("/desk/openings", response_model=DeskSlots, dependencies=[Depends(client_rate_limit)])
def desk_openings(therapist_id: int, d: Desk = Depends(at_desk)) -> DeskSlots:
    if therapist_id not in {t.id for t in _therapists(d)}:
        raise HTTPException(status_code=404, detail="Therapist not found")
    return DeskSlots(items=[DeskSlot(id=s.id, starts_at=s.starts_at, ends_at=s.ends_at) for s in d.db.scalars(select(AvailabilitySlot).where(
        AvailabilitySlot.therapist_id == therapist_id, AvailabilitySlot.starts_at > _now(), AvailabilitySlot.withdrawn_at.is_(None), ~slot_is_taken(), ~slot_is_busy()).order_by(AvailabilitySlot.starts_at).limit(300))])


def _has_been_here(d: Desk):
    return select(Booking.id).where(Booking.client_id == User.id, Booking.practice_id == d.practice.id).exists()


@router.get("/desk/clients", response_model=DeskClients, dependencies=[Depends(client_rate_limit)])
def desk_clients(q: str, d: Desk = Depends(at_desk)) -> DeskClients:
    """People with a session at this practice, now or before. Somebody new books their first session themselves."""
    words = q.strip().lower()
    if len(words) < 2:
        return DeskClients(items=[])
    rows = d.db.scalars(select(User).where(User.role == UserRole.client, User.is_active.is_(True), _has_been_here(d),
                                           or_(func.lower(User.name).contains(words, autoescape=True), User.email.startswith(words, autoescape=True))).order_by(User.name).limit(10)).all()
    return DeskClients(items=[DeskClient(id=u.id, name=u.name or "", email=u.email) for u in rows])


@router.post("/desk/bookings", response_model=BookingOut, dependencies=[Depends(client_rate_limit)])
def desk_book(payload: DeskBookingIn, d: Desk = Depends(at_desk)) -> dict[str, object]:
    client = d.db.scalar(select(User).where(User.id == payload.client_id, User.role == UserRole.client, User.is_active.is_(True), _has_been_here(d)))
    if client is None:
        raise HTTPException(status_code=404, detail="Client not found")
    d.db.add(AuditLog(action="booking.desk_book", actor_id=d.user.id, entity_type="availability_slot", entity_id=payload.availability_slot_id, details={}))
    out = make_booking(d.db, client, payload.availability_slot_id, d.practice.id)
    notify_user(d.db, client.id, "session_booked", "/client/sessions")
    d.db.commit()
    return out


def _session(d: Desk, booking_id: int) -> tuple[Booking, AvailabilitySlot, TherapistProfile]:
    booking = _lock_booking(d.db, booking_id)
    if booking is None or booking.practice_id != d.practice.id:
        raise HTTPException(status_code=404, detail="Session not found")
    slot = d.db.get_one(AvailabilitySlot, booking.availability_slot_id)
    if booking.status == CANCELLED:
        raise HTTPException(status_code=409, detail="This session was cancelled")
    if slot.starts_at <= _now():
        raise HTTPException(status_code=409, detail="This session has already started")
    return booking, slot, d.db.get_one(TherapistProfile, slot.therapist_id)


@router.post("/desk/bookings/{booking_id}/cancel", response_model=BookingChangeOut, dependencies=[Depends(client_rate_limit)])
def desk_cancel(booking_id: int, d: Desk = Depends(at_desk)) -> dict[str, object]:
    """No late fee: the practice decided. The time opens again for others."""
    booking, slot, profile = _session(d, booking_id)
    return end_booking(d.db, booking, slot, profile, d.user)


@router.post("/desk/bookings/{booking_id}/move", response_model=BookingChangeOut, dependencies=[Depends(client_rate_limit)])
def desk_move(booking_id: int, payload: DeskMoveIn, d: Desk = Depends(at_desk)) -> dict[str, object]:
    booking, slot, profile = _session(d, booking_id)
    return move_booking(d.db, booking, slot, profile, payload.availability_slot_id, d.user)


@router.get("/desk/invoices", response_model=DeskInvoices, dependencies=[Depends(client_rate_limit)])
def desk_invoices(show: Literal["open", "all"] = "open", d: Desk = Depends(at_desk)) -> DeskInvoices:
    client = aliased(User)
    q = select(Invoice, User.name, client.name).join(User, User.id == Invoice.therapist_user_id).join(client, client.id == Invoice.client_id).where(Invoice.practice_id == d.practice.id)
    q = q.where(Invoice.status.in_(("due", "reported"))) if show == "open" else q
    return DeskInvoices(items=[DeskInvoice(id=r.id, number=r.number, client=who or "", therapist=therapist or "", total=r.total, status=cast(Status, r.status), method=r.method, reference=r.reference,
                                           due_on=r.due_on, created_at=r.created_at, paid_at=r.paid_at) for r, therapist, who in d.db.execute(q.order_by(Invoice.id.desc()).limit(200))])


@router.post("/desk/invoices/{invoice_id}/paid", response_model=DeskInvoices, dependencies=[Depends(client_rate_limit)])
def desk_paid(invoice_id: int, payload: ConfirmIn, d: Desk = Depends(at_desk)) -> DeskInvoices:
    row = d.db.scalar(select(Invoice).where(Invoice.id == invoice_id, Invoice.practice_id == d.practice.id).with_for_update())
    if row is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if row.status not in ("due", "reported", "paid"):
        raise HTTPException(status_code=409, detail="This invoice was cancelled or refunded")
    if row.status != "paid":
        row.status, row.method, row.paid_at, row.reference = "paid", payload.method, _now(), payload.reference or row.reference
        d.db.add(AuditLog(action="invoice.paid", actor_id=d.user.id, entity_type="invoice", entity_id=row.id, details={"method": payload.method, "by": "front_desk"}))
        notify_user(d.db, row.client_id, "payment_confirmed", f"/client/invoices/{row.id}")
        d.db.commit()
    return desk_invoices("open", d)
