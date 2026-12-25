"""Moving a practice in: a therapist pastes the client list they keep in a spreadsheet, checks it, and sends invitations.
A client is linked to the therapist only when they accept, and brings along any sessions they had already paid for."""
from __future__ import annotations

import csv
import hashlib
import io
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app import outbox
from backend.app.accounts import _signed_in
from backend.app.auth import get_optional_current_user, hash_password, require_roles, therapist_has_client
from backend.app.billing import IST
from backend.app.bookings import CANCELLED
from backend.app.db import get_db, system_privileges
from backend.app.models import (
    AuditLog,
    AvailabilitySlot,
    Booking,
    CasePlan,
    ClientInvite,
    ClientPackage,
    Practice,
    TherapistProfile,
    User,
    UserRole,
)
from backend.app.notifications import notify_user
from backend.app.ratelimit import invite_rate_limit, rate_limit
from backend.app.schemas import BaseModel
from backend.app.signin import public_base

COUNT_RE = re.compile(r"[0-9]{1,3}")  # isdigit() also accepts characters int() cannot read
router = APIRouter(tags=["move-in"])
therapist_only = require_roles(UserRole.therapist)
import_limit = rate_limit("client_import", "RATE_LIMIT_CLIENT_IMPORT_PER_HOUR", 30, window_seconds=3600, scopes={"user": 1})
INVITE_DAYS, MAX_ROWS, PACKAGE_DAYS = 30, 300, 365
EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[A-Za-z]{2,}$")
HEADERS = {"name": ("name", "client", "client name", "full name", "नाम"), "email": ("email", "e-mail", "email address", "mail", "ईमेल"),
           "phone": ("phone", "mobile", "whatsapp", "phone number", "mobile number", "contact", "फ़ोन", "मोबाइल"),
           "sessions": ("sessions left", "sessions paid", "sessions", "paid sessions", "balance", "credits", "बचे सत्र")}
Problem = Literal["no_email", "no_name", "bad_sessions", "twice"]


class ImportIn(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)  # rows copied from a spreadsheet, or a CSV file
    send: bool = False


class ImportRow(BaseModel):
    line: int
    name: str
    email: str
    phone: str | None = None  # never stored; it only makes the WhatsApp button on this screen
    sessions_paid: int = 0
    status: Literal["ready", "invited", "again", "client", "problem"]  # again: invited before, gets a new link
    problem: Problem | None = None
    link: str | None = None  # shown once


class ImportOut(BaseModel):
    items: list[ImportRow]
    sent: bool


class InviteItem(BaseModel):
    id: int
    name: str
    email: str
    sessions_paid: int
    status: str  # pending | expired | declined
    created_at: datetime


class MyClient(BaseModel):
    id: int
    name: str
    next_session: datetime | None = None
    last_session: datetime | None = None
    sessions_left: int


class MyClientsOut(BaseModel):
    clients: list[MyClient]
    invites: list[InviteItem]


class InviteTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=100)


class ClientInvitePreview(BaseModel):
    practice: str
    therapist: str
    therapist_id: int
    name: str
    email: str
    sessions_paid: int
    has_account: bool


class ClientInviteAcceptIn(InviteTokenIn):
    password: str | None = Field(default=None, min_length=8, max_length=200)  # only when they have no account yet
    name: str | None = Field(default=None, min_length=1, max_length=150)
    language: Literal["en", "hi"] = "en"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------- reading the list ----------

def _columns(first: list[str]) -> dict[str, int] | None:
    names = [c.strip().lower() for c in first]
    found = {field: next((i for i, n in enumerate(names) if n in words), None) for field, words in HEADERS.items()}
    return {f: i for f, i in found.items() if i is not None} if found["email"] is not None else None


def _guess(cells: list[str]) -> dict[str, str]:
    """No header row: an address looks like an address, a long number is a phone, a short one is a count, the rest is the name."""
    out: dict[str, str] = {}
    for cell in cells:
        digits = re.sub(r"\D", "", cell)
        key = ("email" if "@" in cell else "sessions" if cell.isdigit() and len(cell) <= 3 else
               "phone" if len(digits) >= 10 and not re.search(r"[^\W\d_]", cell) else "name")
        if cell and key not in out:
            out[key] = cell
    return out


def read_rows(raw: str) -> list[ImportRow]:
    lines = raw.lstrip("\ufeff").strip("\r\n")
    head = lines.split("\n", 1)[0]
    delimiter = "\t" if "\t" in head else ";" if head.count(";") > head.count(",") else ","
    table = [[c.strip() for c in row] for row in csv.reader(io.StringIO(lines), delimiter=delimiter)]
    columns = _columns(table[0]) if table else None
    rows, seen = [], set()
    for number, cells in enumerate(table, 1):
        if not any(cells) or (columns is not None and number == 1):
            continue
        got = _guess(cells) if columns is None else {f: cells[i] for f, i in columns.items() if i < len(cells)}
        email, name, count = got.get("email", "").lower(), got.get("name", "")[:150], got.get("sessions", "") or "0"
        phone = re.sub(r"\D", "", got.get("phone", "")).lstrip("0")
        phone = "91" + phone if len(phone) == 10 else phone
        problem: Problem | None = ("no_email" if not EMAIL_RE.match(email) or len(email) > 255 else "no_name" if not name else
                                   "bad_sessions" if not COUNT_RE.fullmatch(count) or int(count) > 100 else "twice" if email in seen else None)
        seen.add(email)
        rows.append(ImportRow(line=number, name=name, email=email[:255], phone=phone if 11 <= len(phone) <= 15 else None,
                              sessions_paid=0 if problem == "bad_sessions" else int(count) if COUNT_RE.fullmatch(count) else 0,
                              status="problem" if problem else "ready", problem=problem))
    return rows


# ---------- therapist ----------

@router.post("/therapists/me/clients/import", dependencies=[Depends(import_limit)], response_model=ImportOut)
def import_clients(payload: ImportIn, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> ImportOut:
    """Without `send` this only checks the list. Rows with a problem are never sent."""
    profile = db.scalar(select(TherapistProfile).where(TherapistProfile.user_id == user.id))
    if profile is None or profile.practice_id is None or not profile.verified or profile.left_practice_at is not None:
        raise HTTPException(status_code=409, detail="You can invite clients once you are verified and part of a practice")
    rows = read_rows(payload.text)
    if not rows:
        raise HTTPException(status_code=422, detail="There are no clients in this list")
    if len(rows) > MAX_ROWS:
        raise HTTPException(status_code=422, detail=f"Add up to {MAX_ROWS} clients at a time")
    good = {r.email: r for r in rows if r.status == "ready"}
    invites = {i.email: i for i in db.scalars(select(ClientInvite).where(ClientInvite.therapist_user_id == user.id, ClientInvite.email.in_(good)).with_for_update())}
    accounts = {u.email: u.id for u in db.scalars(select(User).where(User.email.in_(good)))}
    practice = db.get_one(Practice, profile.practice_id)
    for email, row in good.items():
        if email in accounts and therapist_has_client(db, user.id, accounts[email]):
            row.status = "client"
        elif email in invites:
            row.status = "again"
        if not payload.send or row.status == "client":
            continue
        token, now = secrets.token_urlsafe(32), _now()
        invite = invites.get(email) or ClientInvite(therapist_user_id=user.id, email=email)
        invite.name, invite.sessions_paid, invite.token_hash = row.name, row.sessions_paid, _hash(token)
        invite.status, invite.created_at, invite.expires_at, invite.accepted_user_id = "pending", now, now + timedelta(days=INVITE_DAYS), None
        db.add(invite)
        row.link, row.status = f"{public_base(practice)}/continue#token={token}", "invited"  # fragment: never sent to a server
        outbox.add(db, "email", f"client-invite:{_hash(token)[:32]}", {  # sent by the worker, so a long list does not wait here
            "to": email, "subject": f"{practice.name} has moved to Saarthi",
            "body": (f"Hello {row.name},\n\n{user.name or 'Your therapist'} at {practice.name} now uses Saarthi for sessions, messages and payments, and invites you to continue there.\n\n"
                     f"Set up your space: {row.link}\n\nThe link works once and expires in {INVITE_DAYS} days. If you were not expecting this, you can ignore it.\n")})
    if payload.send:
        db.add(AuditLog(action="clients.invite", actor_id=user.id, entity_type="practice", entity_id=practice.id, details={"count": sum(r.status == "invited" for r in rows)}))
        try:
            db.commit()
        except IntegrityError as exc:  # the same list sent twice at once
            db.rollback()
            raise HTTPException(status_code=409, detail="This list is already being sent") from exc
    return ImportOut(items=rows, sent=payload.send)


@router.get("/therapists/me/clients", response_model=MyClientsOut)
def my_clients(db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> MyClientsOut:
    now, found = _now(), {i: MyClient(id=i, name="", sessions_left=0) for i in db.scalars(select(CasePlan.client_id).where(CasePlan.therapist_user_id == user.id).distinct())}
    for client, starts, ends in db.execute(select(Booking.client_id, AvailabilitySlot.starts_at, AvailabilitySlot.ends_at).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id)
                                           .join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id)
                                           .where(TherapistProfile.user_id == user.id, Booking.status != CANCELLED).order_by(AvailabilitySlot.starts_at)):
        row = found.setdefault(client, MyClient(id=client, name="", sessions_left=0))
        if ends < now:
            row.last_session = starts
        elif row.next_session is None:
            row.next_session = starts
    for i, name in db.execute(select(User.id, User.name).where(User.id.in_(found))):
        found[i].name = name or f"Client #{i}"
    from backend.app.packages import _bought

    for i in db.scalars(select(ClientPackage.client_id).where(ClientPackage.therapist_user_id == user.id).distinct()).all():
        if i in found:
            found[i].sessions_left = sum(p.left for p in _bought(db, i, user.id).items if p.status == "ready")
    invites = db.scalars(select(ClientInvite).where(ClientInvite.therapist_user_id == user.id, ClientInvite.status != "accepted").order_by(ClientInvite.id.desc())).all()
    return MyClientsOut(clients=sorted(found.values(), key=lambda c: c.name.lower()), invites=[
        InviteItem(id=i.id, name=i.name, email=i.email, sessions_paid=i.sessions_paid, created_at=i.created_at,
                   status="expired" if i.status == "pending" and i.expires_at <= now else i.status) for i in invites])


@router.delete("/therapists/me/clients/invites/{invite_id}", response_model=MyClientsOut)
def withdraw_invite(invite_id: int, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> MyClientsOut:
    row = db.scalar(select(ClientInvite).where(ClientInvite.id == invite_id, ClientInvite.therapist_user_id == user.id, ClientInvite.status != "accepted").with_for_update())
    if row is None:
        raise HTTPException(status_code=404, detail="Invitation not found")
    db.delete(row)  # the address of someone who is not a client is not kept
    db.commit()
    return my_clients(db, user)


# ---------- the invited client ----------

def _load(db: Session, token: str) -> tuple[ClientInvite, TherapistProfile, User, Practice]:
    """Ask with system privileges: the person may have no account yet, and holding the token is the permission."""
    row = db.execute(select(ClientInvite, TherapistProfile, User, Practice).join(TherapistProfile, TherapistProfile.user_id == ClientInvite.therapist_user_id)
                     .join(User, User.id == ClientInvite.therapist_user_id).join(Practice, Practice.id == TherapistProfile.practice_id)
                     .where(ClientInvite.token_hash == _hash(token)).with_for_update(of=ClientInvite)).first()
    if row is None or row[0].status != "pending" or row[0].expires_at <= _now() or not row[2].is_active or row[1].left_practice_at is not None:
        raise HTTPException(status_code=410, detail="This invitation has expired or was already used. Ask your therapist for a new one.")
    return row[0], row[1], row[2], row[3]


@router.post("/client-invites/preview", dependencies=[Depends(invite_rate_limit)], response_model=ClientInvitePreview)
def preview_client_invite(payload: InviteTokenIn, db: Session = Depends(get_db)) -> ClientInvitePreview:
    with system_privileges(db):
        invite, profile, therapist, practice = _load(db, payload.token)
        has_account = db.scalar(select(User.id).where(User.email == invite.email)) is not None
        return ClientInvitePreview(practice=practice.name, therapist=therapist.name or "", therapist_id=profile.id, name=invite.name, email=invite.email,
                                   sessions_paid=invite.sessions_paid, has_account=has_account)


@router.post("/client-invites/accept", dependencies=[Depends(invite_rate_limit)])
def accept_client_invite(payload: ClientInviteAcceptIn, request: Request, db: Session = Depends(get_db), user: User | None = Depends(get_optional_current_user)) -> JSONResponse:
    with system_privileges(db):
        invite, profile, therapist, _ = _load(db, payload.token)
        account = db.scalar(select(User).where(User.email == invite.email))
        if account is None:
            if payload.password is None:
                raise HTTPException(status_code=422, detail="Choose a password for your new account")
            account = User(email=invite.email, password_hash=hash_password(payload.password), role=UserRole.client, language=payload.language,
                           name=(payload.name or invite.name).strip() or invite.name, is_verified=False)
            db.add(account)
        elif user is None or user.id != account.id:  # the link alone never opens an existing account
            raise HTTPException(status_code=401, detail=f"Log in as {invite.email} to accept this invitation")
        elif account.role != UserRole.client:
            raise HTTPException(status_code=409, detail="This address belongs to a staff account. Ask your therapist to invite another address.")
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(status_code=409, detail="This address has an account now. Log in to accept.") from exc
        if not therapist_has_client(db, therapist.id, account.id):  # an empty plan is what makes them this therapist's client
            db.add(CasePlan(client_id=account.id, therapist_user_id=therapist.id, version=1, approach=(profile.approaches or ["Not decided yet"])[0][:32], formulation_text="", goals_json=[]))
        if invite.sessions_paid:
            db.add(ClientPackage(client_id=account.id, therapist_user_id=therapist.id, invoice_id=None, title="Paid before joining Saarthi", sessions=invite.sessions_paid, used=0,
                                 expires_on=_now().astimezone(IST).date() + timedelta(days=PACKAGE_DAYS)))
        invite.status, invite.accepted_user_id = "accepted", account.id
        notify_user(db, therapist.id, "client_joined", f"/therapist/clients/{account.id}")
        db.add(AuditLog(action="clients.join", actor_id=account.id, entity_type="user", entity_id=account.id, details={"therapist_user_id": therapist.id}))
        db.commit()
    return _signed_in(request, account)


@router.post("/client-invites/decline", dependencies=[Depends(invite_rate_limit)], status_code=204)
def decline_client_invite(payload: InviteTokenIn, db: Session = Depends(get_db)) -> None:
    with system_privileges(db):
        invite, _, _, _ = _load(db, payload.token)
        invite.status = "declined"
        db.commit()
