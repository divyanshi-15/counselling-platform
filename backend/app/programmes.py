"""Company programmes: an employer pays a practice for a number of sessions for each of its staff.

The promise to staff is that nobody at work learns who joined. So the owner and the company see no names, the number of
people only in steps of five, and nothing about people at all until five have joined. The owner sees how many sessions to
bill. A booking is paid from the programme first, then from the client's own package, and otherwise invoiced."""
from __future__ import annotations

import hashlib
import secrets
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.auth import require_roles
from backend.app.billing import IST, _own_practice, _paise
from backend.app.db import get_db, system_privileges
from backend.app.models import AuditLog, AvailabilitySlot, Booking, Practice, Programme, ProgrammeMember, TherapistProfile, User, UserRole
from backend.app.plans import needs_extras
from backend.app.ratelimit import client_rate_limit, invite_rate_limit
from backend.app.schemas import BaseModel
from backend.app.signin import public_base

router = APIRouter(tags=["programmes"])
owner = require_roles(UserRole.practice_owner)
client_only = require_roles(UserRole.client)
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I: codes are read aloud and typed
CODE_LENGTH = 10
SMALL_GROUP = 5


class ProgrammeIn(BaseModel):
    company: str = Field(min_length=2, max_length=120)
    sessions_each: int = Field(ge=1, le=52)
    people: int = Field(ge=SMALL_GROUP, le=10_000)
    price: Decimal = Field(ge=0, le=100_000, decimal_places=2)  # rupees for each session, before tax
    starts_on: date
    ends_on: date

    @model_validator(mode="after")
    def _dates(self) -> ProgrammeIn:
        if not timedelta(days=27) <= self.ends_on - self.starts_on <= timedelta(days=1100):
            raise ValueError("A programme runs for at least four weeks and at most three years")
        return self


class MonthOut(BaseModel):
    month: str  # 2027-01
    sessions: int
    amount: int  # paise, before tax


class ProgrammeOut(BaseModel):
    id: int
    company: str
    code: str
    join_link: str
    sessions_each: int
    people: int
    price: int
    starts_on: date
    ends_on: date
    open: bool
    joined_at_least: int | None  # in steps of five; None: fewer than five so far
    sessions: int
    months: list[MonthOut]
    has_report_link: bool


class ProgrammesOut(BaseModel):
    items: list[ProgrammeOut]


class ReportLinkOut(BaseModel):
    link: str  # shown once


class ProgrammePreview(BaseModel):
    company: str
    practice: str
    practice_slug: str
    sessions_each: int
    ends_on: date


class MyProgramme(ProgrammePreview):
    left: int
    open: bool


class MyProgrammesOut(BaseModel):
    items: list[MyProgramme]


class ReportTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=100)


class ReportMonth(BaseModel):
    first_month: str  # small months are counted together with the next ones
    month: str
    sessions: int | None  # None: fewer than five people that month


class CompanyReportOut(BaseModel):
    company: str
    practice: str
    starts_on: date
    ends_on: date
    sessions_each: int
    people: int
    joined_at_least: int | None
    sessions: int | None
    months: list[ReportMonth]


def _today() -> date:
    return datetime.now(IST).date()


def _open(p: Programme, day: date) -> bool:
    return p.closed_at is None and p.starts_on <= day <= p.ends_on


def _step(count: int) -> int | None:
    return count // SMALL_GROUP * SMALL_GROUP or None


@dataclass(frozen=True)
class Period:
    first: str
    last: str
    sessions: int


def _visits(db: Session, programme_id: int) -> Sequence[tuple[str, int, int]]:
    """Month, person, sessions. Ask with system privileges, and let only `periods` of it out."""
    month = func.to_char(func.timezone("Asia/Kolkata", AvailabilitySlot.starts_at), "YYYY-MM")
    return db.execute(select(month, Booking.client_id, func.count(Booking.id)).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id).where(
        Booking.programme_id == programme_id, AvailabilitySlot.starts_at <= datetime.now(timezone.utc)).group_by(month, Booking.client_id).order_by(month)).tuples().all()


def periods(visits: Sequence[tuple[str, int, int]]) -> tuple[list[Period], Period | None]:
    """Months put together until five different people came in each stretch, and what is left over at the end."""
    done: list[Period] = []
    first, last, sessions, people = "", "", 0, set[int]()
    for month in sorted({v[0] for v in visits}):
        first, last = first or month, month
        for _, person, count in (v for v in visits if v[0] == month):
            people.add(person)
            sessions += count
        if len(people) >= SMALL_GROUP:
            done.append(Period(first, last, sessions))
            first, sessions, people = "", 0, set()
    return done, Period(first, last, sessions) if first else None


def _joined(db: Session, programme_id: int, before: datetime | None = None) -> int:
    q = select(func.count(ProgrammeMember.id)).where(ProgrammeMember.programme_id == programme_id)
    return db.scalar(q if before is None else q.where(ProgrammeMember.joined_at < before)) or 0


def _out(db: Session, p: Programme, practice: Practice) -> ProgrammeOut:
    with system_privileges(db):  # counts only; owners cannot read the members
        joined, visits = _joined(db, p.id), _visits(db, p.id)
    months = Counter[str]()
    for month, _, count in visits:
        months[month] += count
    return ProgrammeOut(id=p.id, company=p.company, code=p.code, join_link=f"{public_base(practice)}/join/{p.code}", sessions_each=p.sessions_each, people=p.people, price=p.price,
                        starts_on=p.starts_on, ends_on=p.ends_on, open=p.closed_at is None and p.ends_on >= _today(), joined_at_least=_step(joined), sessions=months.total(),
                        months=[MonthOut(month=m, sessions=n, amount=n * p.price) for m, n in sorted(months.items())], has_report_link=p.report_hash is not None)


# ---------- used by bookings; the caller's transaction ----------

def use_one(db: Session, booking: Booking, therapist: TherapistProfile, starts_at: datetime) -> bool:
    day = starts_at.astimezone(IST).date()
    with system_privileges(db):  # clients can read their membership, not change it
        found = db.execute(select(ProgrammeMember, Programme).join(Programme, Programme.id == ProgrammeMember.programme_id).where(
            ProgrammeMember.client_id == booking.client_id, Programme.practice_id == therapist.practice_id, Programme.closed_at.is_(None), Programme.starts_on <= day,
            Programme.ends_on >= day, ProgrammeMember.used < Programme.sessions_each).order_by(Programme.ends_on, Programme.id).limit(1)
            .with_for_update(of=ProgrammeMember).execution_options(populate_existing=True)).first()
        if found is None:
            return False
        found[0].used += 1
        booking.programme_id = found[1].id
        db.flush()
        return True


def give_back(db: Session, booking: Booking) -> None:
    if booking.programme_id is None:
        return
    with system_privileges(db):
        row = db.scalar(select(ProgrammeMember).where(ProgrammeMember.programme_id == booking.programme_id, ProgrammeMember.client_id == booking.client_id)
                        .with_for_update().execution_options(populate_existing=True))
        if row is not None and row.used > 0:
            row.used -= 1
        booking.programme_id = None
        db.flush()


# ---------- owner ----------

@router.get("/owner/practices/{practice_id}/programmes", response_model=ProgrammesOut)
def programmes(practice_id: int, db: Session = Depends(get_db), user: User = Depends(owner)) -> ProgrammesOut:
    practice = _own_practice(db, practice_id, user)
    return ProgrammesOut(items=[_out(db, p, practice) for p in db.scalars(select(Programme).where(Programme.practice_id == practice_id).order_by(Programme.id.desc())).all()])


@router.post("/owner/practices/{practice_id}/programmes", response_model=ProgrammeOut)
def add_programme(practice_id: int, payload: ProgrammeIn, db: Session = Depends(get_db), user: User = Depends(owner)) -> ProgrammeOut:
    practice = _own_practice(db, practice_id, user)
    if practice.status != "published" or not practice.verified:
        raise HTTPException(status_code=409, detail="Your practice has to be published and verified first, so staff can find your therapists")
    needs_extras(db, practice.id)
    if payload.ends_on < _today():
        raise HTTPException(status_code=422, detail="The programme would already be over")
    row = Programme(practice_id=practice.id, company=payload.company.strip(), code="".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH)), sessions_each=payload.sessions_each,
                    people=payload.people, price=_paise(payload.price), starts_on=payload.starts_on, ends_on=payload.ends_on)
    db.add(row)
    db.flush()
    db.add(AuditLog(action="programme.add", actor_id=user.id, entity_type="programme", entity_id=row.id, details={"practice_id": practice.id}))
    db.commit()
    return _out(db, row, practice)


def _mine(db: Session, programme_id: int, user: User) -> tuple[Programme, Practice]:
    row = db.execute(select(Programme, Practice).join(Practice, Practice.id == Programme.practice_id).where(Programme.id == programme_id, Practice.owner_id == user.id)).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Programme not found")
    return row[0], row[1]


@router.post("/owner/programmes/{programme_id}/close", response_model=ProgrammeOut)
def close_programme(programme_id: int, db: Session = Depends(get_db), user: User = Depends(owner)) -> ProgrammeOut:
    """Nobody else can join and no new session is paid by it. Sessions already booked stay paid."""
    row, practice = _mine(db, programme_id, user)
    row.closed_at = row.closed_at or datetime.now(timezone.utc)
    db.add(AuditLog(action="programme.close", actor_id=user.id, entity_type="programme", entity_id=row.id, details={}))
    db.commit()
    return _out(db, row, practice)


@router.post("/owner/programmes/{programme_id}/report-link", response_model=ReportLinkOut)
def make_report_link(programme_id: int, db: Session = Depends(get_db), user: User = Depends(owner)) -> ReportLinkOut:
    """A link for the company's HR team. Making a new one stops the old one."""
    row, practice = _mine(db, programme_id, user)
    token = secrets.token_urlsafe(32)
    row.report_hash = hashlib.sha256(token.encode()).hexdigest()
    db.add(AuditLog(action="programme.report_link", actor_id=user.id, entity_type="programme", entity_id=row.id, details={}))
    db.commit()
    return ReportLinkOut(link=f"{public_base(practice)}/company-report#token={token}")


# ---------- the company ----------

@router.post("/company-report", dependencies=[Depends(invite_rate_limit)], response_model=CompanyReportOut)
def company_report(payload: ReportTokenIn, db: Session = Depends(get_db)) -> CompanyReportOut:
    with system_privileges(db):  # holding the link is the permission; only grouped numbers leave this block
        row = db.execute(select(Programme, Practice).join(Practice, Practice.id == Programme.practice_id).where(
            Programme.report_hash == hashlib.sha256(payload.token.encode()).hexdigest())).first()
        if row is None:
            raise HTTPException(status_code=404, detail="This link no longer works. Ask the practice for a new one.")
        p, practice = row
        # Finished months only. Numbers that moved during the month would show when somebody joined or had a session.
        this_month = datetime.combine(_today().replace(day=1), time(), tzinfo=IST)
        joined = _step(_joined(db, p.id, this_month))
        done, rest = periods([v for v in _visits(db, p.id) if v[0] < this_month.strftime("%Y-%m")])
        return CompanyReportOut(company=p.company, practice=practice.name, starts_on=p.starts_on, ends_on=p.ends_on, sessions_each=p.sessions_each, people=p.people, joined_at_least=joined,
                                sessions=sum(d.sessions for d in done) if joined else None,
                                months=[*(ReportMonth(first_month=d.first, month=d.last, sessions=d.sessions) for d in done),
                                        *([ReportMonth(first_month=rest.first, month=rest.last, sessions=None)] if rest else [])] if joined else [])


# ---------- staff ----------

def _by_code(db: Session, code: str, *, lock: bool = False) -> tuple[Programme, Practice]:
    q = select(Programme, Practice).join(Practice, Practice.id == Programme.practice_id).where(
        Programme.code == "".join(c for c in code.upper() if c.isalnum()), Practice.status == "published", Practice.verified.is_(True))
    row = db.execute(q.with_for_update(of=Programme) if lock else q).first()
    if row is None or row[0].closed_at is not None or row[0].ends_on < _today():
        raise HTTPException(status_code=404, detail="This code does not work. Check it with your company, or ask whether the programme has ended.")
    return row[0], row[1]


@router.get("/programmes/{code}", dependencies=[Depends(invite_rate_limit)], response_model=ProgrammePreview)
def look_up(code: str, db: Session = Depends(get_db)) -> ProgrammePreview:
    with system_privileges(db):
        p, practice = _by_code(db, code)
        return ProgrammePreview(company=p.company, practice=practice.name, practice_slug=practice.slug, sessions_each=p.sessions_each, ends_on=p.ends_on)


@router.post("/programmes/{code}/join", dependencies=[Depends(invite_rate_limit)], response_model=MyProgrammesOut)
def join(code: str, db: Session = Depends(get_db), user: User = Depends(client_only)) -> MyProgrammesOut:
    with system_privileges(db):
        p, _ = _by_code(db, code, lock=True)
        if db.scalar(select(ProgrammeMember.id).where(ProgrammeMember.programme_id == p.id, ProgrammeMember.client_id == user.id)) is None:
            if _joined(db, p.id) >= p.people:
                raise HTTPException(status_code=409, detail="This programme cannot take new people at the moment.")
            db.add(ProgrammeMember(programme_id=p.id, client_id=user.id, used=0))
        try:
            db.commit()
        except IntegrityError:  # two taps at once
            db.rollback()
    return my_programmes(db, user)


@router.get("/client/programmes", dependencies=[Depends(client_rate_limit)], response_model=MyProgrammesOut)
def my_programmes(db: Session = Depends(get_db), user: User = Depends(client_only)) -> MyProgrammesOut:
    with system_privileges(db):  # their own memberships only
        rows = db.execute(select(ProgrammeMember, Programme, Practice).join(Programme, Programme.id == ProgrammeMember.programme_id).join(Practice, Practice.id == Programme.practice_id)
                          .where(ProgrammeMember.client_id == user.id).order_by(Programme.ends_on.desc())).all()
    return MyProgrammesOut(items=[MyProgramme(company=p.company, practice=practice.name, practice_slug=practice.slug, sessions_each=p.sessions_each, ends_on=p.ends_on,
                                              left=max(0, p.sessions_each - m.used), open=_open(p, max(_today(), p.starts_on))) for m, p, practice in rows])
