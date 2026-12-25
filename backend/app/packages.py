"""Session packages: a therapist offers several sessions at one price, a client buys one with a normal invoice, and once that is
paid each booking uses one session from it instead of being invoiced."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.app.auth import require_roles, require_therapist_of_client
from backend.app.billing import IST, _paise, _profile, create_invoice
from backend.app.db import get_db, system_privileges
from backend.app.models import Booking, ClientPackage, Invoice, SessionPackage, TherapistProfile, User, UserRole
from backend.app.ratelimit import client_rate_limit
from backend.app.schemas import BaseModel

router = APIRouter(tags=["packages"])


class PackageIn(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    sessions: int = Field(ge=2, le=50)
    price: Decimal = Field(gt=0, le=200_000, decimal_places=2)  # rupees for the whole package, before tax
    valid_days: int = Field(default=180, ge=30, le=730)


class PackageOut(BaseModel):
    id: int
    title: str
    sessions: int
    price: int  # paise, before tax
    valid_days: int
    active: bool


class PackagesOut(BaseModel):
    items: list[PackageOut]


class BuyIn(BaseModel):
    key: str = Field(min_length=8, max_length=64)


class BoughtOut(BaseModel):
    invoice_id: int


class ClientPackageOut(BaseModel):
    id: int
    title: str
    therapist: str
    therapist_id: int
    sessions: int
    left: int
    expires_on: date
    status: str  # to_pay | ready | used | expired | ended
    invoice_id: int | None = None  # None: paid before they joined Saarthi


class ClientPackagesOut(BaseModel):
    items: list[ClientPackageOut]


def _out(p: SessionPackage) -> PackageOut:
    return PackageOut(id=p.id, title=p.title, sessions=p.sessions, price=p.price, valid_days=p.valid_days, active=p.active)


# ---------- used by bookings; the caller's transaction ----------

def use_one(db: Session, booking: Booking, therapist_user_id: int, starts_at: datetime) -> bool:
    """Pay for this booking from a package, the one that runs out first. The row lock stops two bookings sharing one session."""
    with system_privileges(db):  # clients can read their packages, not change them
        row = db.scalar(select(ClientPackage).outerjoin(Invoice, Invoice.id == ClientPackage.invoice_id).where(
            ClientPackage.client_id == booking.client_id, ClientPackage.therapist_user_id == therapist_user_id, or_(ClientPackage.invoice_id.is_(None), Invoice.status == "paid"),
            ClientPackage.used < ClientPackage.sessions, ClientPackage.expires_on >= starts_at.astimezone(IST).date())
            .order_by(ClientPackage.expires_on, ClientPackage.id).limit(1).with_for_update(of=ClientPackage).execution_options(populate_existing=True))
        if row is None:
            return False
        row.used += 1
        booking.client_package_id = row.id
        db.flush()
        return True


def covers(db: Session, booking: Booking, starts_at: datetime) -> bool:
    """A session paid for by a package or an employer can only move to a day they still cover."""
    from backend.app.models import Programme

    day = starts_at.astimezone(IST).date()
    with system_privileges(db):
        package = db.get(ClientPackage, booking.client_package_id) if booking.client_package_id else None
        programme = db.get(Programme, booking.programme_id) if booking.programme_id else None
        return (package is None or package.expires_on >= day) and (programme is None or programme.starts_on <= day <= programme.ends_on)


def give_back(db: Session, booking: Booking) -> None:
    """The session was cancelled in time, or by the therapist."""
    from backend.app import programmes

    programmes.give_back(db, booking)
    if booking.client_package_id is None:
        return
    with system_privileges(db):
        row = db.scalar(select(ClientPackage).where(ClientPackage.id == booking.client_package_id).with_for_update().execution_options(populate_existing=True))
        if row is not None and row.used > 0:
            row.used -= 1
        booking.client_package_id = None
        db.flush()


# ---------- therapist ----------

@router.get("/therapists/me/packages", response_model=PackagesOut)
def my_packages(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.therapist))) -> PackagesOut:
    return PackagesOut(items=[_out(p) for p in db.scalars(select(SessionPackage).where(SessionPackage.therapist_user_id == user.id, SessionPackage.active.is_(True)).order_by(SessionPackage.id))])


@router.post("/therapists/me/packages", response_model=PackageOut)
def add_package(payload: PackageIn, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.therapist))) -> PackageOut:
    _profile(db, user)
    if len(my_packages(db, user).items) >= 10:
        raise HTTPException(status_code=409, detail="You can offer up to ten packages. Withdraw one first.")
    row = SessionPackage(therapist_user_id=user.id, title=payload.title.strip(), sessions=payload.sessions, price=_paise(payload.price), valid_days=payload.valid_days, active=True)
    db.add(row)
    db.commit()
    return _out(row)


@router.delete("/therapists/me/packages/{package_id}", response_model=PackagesOut)
def withdraw_package(package_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.therapist))) -> PackagesOut:
    row = db.scalar(select(SessionPackage).where(SessionPackage.id == package_id, SessionPackage.therapist_user_id == user.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Package not found")
    row.active = False
    db.commit()
    return my_packages(db, user)


@router.get("/clients/{client_id}/packages", response_model=ClientPackagesOut)
def packages_of_client(client_id: int, db: Session = Depends(get_db), user: User = Depends(require_therapist_of_client)) -> ClientPackagesOut:
    return _bought(db, client_id, user.id)


# ---------- client ----------

@router.get("/therapists/{therapist_id}/packages", response_model=PackagesOut)
def offered_packages(therapist_id: int, db: Session = Depends(get_db)) -> PackagesOut:
    """Public, like the therapist's fee."""
    from backend.app.bookings import public_therapist_query

    row = public_therapist_query(db, therapist_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Therapist not found")
    return PackagesOut(items=[_out(p) for p in db.scalars(select(SessionPackage).where(
        SessionPackage.therapist_user_id == row[0].user_id, SessionPackage.active.is_(True)).order_by(SessionPackage.sessions))])


@router.post("/packages/{package_id}/buy", dependencies=[Depends(client_rate_limit)], response_model=BoughtOut)
def buy_package(package_id: int, payload: BuyIn, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> BoughtOut:
    from backend.app.bookings import public_therapist_query

    offer = db.scalar(select(SessionPackage).where(SessionPackage.id == package_id, SessionPackage.active.is_(True)))
    listed = offer is not None and public_therapist_query(db).filter(TherapistProfile.user_id == offer.therapist_user_id).first()
    if offer is None or not listed:
        raise HTTPException(status_code=404, detail="Package not found")
    therapist, today = listed[0], datetime.now(IST).date()
    with system_privileges(db):  # a client cannot create invoices or packages directly
        inv = create_invoice(db, client_id=user.id, therapist=therapist, amount=Decimal(offer.price) / 100, description=f"{offer.title} ({offer.sessions} sessions)",
                             key=f"pkg-{user.id}-{payload.key}"[:64], due_on=today)
        if db.scalar(select(ClientPackage.id).where(ClientPackage.invoice_id == inv.id)) is None:
            db.add(ClientPackage(practice_id=inv.practice_id, client_id=user.id, therapist_user_id=offer.therapist_user_id, invoice_id=inv.id, title=offer.title, sessions=offer.sessions,
                                 used=0, expires_on=today + timedelta(days=offer.valid_days)))
        out = BoughtOut(invoice_id=inv.id)
        db.commit()
    return out


def _bought(db: Session, client_id: int, therapist_user_id: int | None = None) -> ClientPackagesOut:
    q = (select(ClientPackage, Invoice.status, User.name, TherapistProfile.id).outerjoin(Invoice, Invoice.id == ClientPackage.invoice_id)
         .join(User, User.id == ClientPackage.therapist_user_id).join(TherapistProfile, TherapistProfile.user_id == ClientPackage.therapist_user_id)
         .where(ClientPackage.client_id == client_id, or_(ClientPackage.invoice_id.is_(None), Invoice.status != "void")).order_by(ClientPackage.id.desc()))
    if therapist_user_id is not None:
        q = q.where(ClientPackage.therapist_user_id == therapist_user_id)
    today, items = datetime.now(timezone.utc).astimezone(IST).date(), []
    with system_privileges(db):  # the therapist's name, even if their practice is no longer listed
        for p, invoice, name, profile_id in db.execute(q).all():
            status = "to_pay" if invoice in ("due", "reported") else "ended" if invoice not in ("paid", None) else "used" if p.used >= p.sessions else "expired" if p.expires_on < today else "ready"
            items.append(ClientPackageOut(id=p.id, title=p.title, therapist=name or "", therapist_id=profile_id, sessions=p.sessions, left=p.sessions - p.used, expires_on=p.expires_on,
                                          status=status, invoice_id=p.invoice_id))
    return ClientPackagesOut(items=items)


@router.get("/client/packages", dependencies=[Depends(client_rate_limit)], response_model=ClientPackagesOut)
def client_packages(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> ClientPackagesOut:
    return _bought(db, user.id)

