"""What a practice pays Saarthi.

Off until SAARTHI_UPI_ID is set: then everything is included and nobody sees a price. Once on, each practice gets a trial
from the day it is first looked at, pays by UPI with a reference, and an admin confirms that the money arrived.

A plan that ends never touches care. Sessions, notes, clients, messages and companies already there carry on; only adding
another therapist, a new company or a new web address waits until the practice pays."""
from __future__ import annotations

import os
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Literal, cast
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.auth import require_roles
from backend.app.billing import IST, _own_practice, owner
from backend.app.db import SessionLocal, get_db, system_privileges
from backend.app.models import AuditLog, PlanPayment, Practice, PracticeInvite, PracticePlan, TherapistProfile, User, UserRole
from backend.app.notifications import notify_user
from backend.app.schemas import BaseModel

router = APIRouter(tags=["plans"])
admin_only = require_roles(UserRole.admin)
Paid = Literal["practice", "clinic"]
TRIAL_DAYS = 30
GRACE_DAYS = 7
YEAR_COSTS = 10  # months: twelve for the price of ten


@dataclass(frozen=True)
class Plan:
    name: str
    price: int  # paise a month
    therapists: int
    extras: bool  # company programmes and an own web address


PLANS = {"starter": Plan("Starter", 0, 1, False), "practice": Plan("Practice", 149_900, 5, False), "clinic": Plan("Clinic", 399_900, 25, True)}


def upi_id() -> str:
    return os.getenv("SAARTHI_UPI_ID", "").strip()


def _today() -> date:
    return datetime.now(IST).date()


def _row(db: Session, practice_id: int) -> PracticePlan:
    db.execute(insert(PracticePlan).values(practice_id=practice_id, plan="starter", trial_until=_today() + timedelta(days=TRIAL_DAYS)).on_conflict_do_nothing())
    return db.scalars(select(PracticePlan).where(PracticePlan.practice_id == practice_id).execution_options(populate_existing=True)).one()


def _in_force(row: PracticePlan) -> str:
    today = _today()
    if row.paid_until is not None and today <= row.paid_until + timedelta(days=GRACE_DAYS):
        return row.plan
    return "clinic" if today <= row.trial_until else "starter"


# ---------- the only two places a plan stops anything ----------

def room_for_therapist(db: Session, practice_id: int, *, inviting: bool) -> None:
    if not upi_id():
        return
    with system_privileges(db):
        plan = PLANS[_in_force(_row(db, practice_id))]
        team = db.scalar(select(func.count(TherapistProfile.id)).where(TherapistProfile.practice_id == practice_id, TherapistProfile.left_practice_at.is_(None))) or 0
        if inviting:
            team += db.scalar(select(func.count(PracticeInvite.id)).where(PracticeInvite.practice_id == practice_id, PracticeInvite.status == "pending",
                                                                          PracticeInvite.expires_at > datetime.now(timezone.utc))) or 0
    if team >= plan.therapists:
        places = f"{plan.therapists} {'therapist' if plan.therapists == 1 else 'therapists'}, counting open invitations"
        raise HTTPException(status_code=402, detail=f"The {plan.name} plan has room for {places}. Choose a bigger plan under Plan." if inviting
                            else "This practice has no room for another therapist on its plan. Please ask the owner.")


def needs_extras(db: Session, practice_id: int) -> None:
    if upi_id():
        with system_privileges(db):
            if not PLANS[_in_force(_row(db, practice_id))].extras:
                raise HTTPException(status_code=402, detail="Company programmes and your own web address are part of the Clinic plan. You can change your plan under Plan.")


# ---------- what people see ----------

class PlanInfo(BaseModel):
    key: str
    name: str
    price: int
    year: int
    therapists: int
    extras: bool


class PlansOut(BaseModel):
    on: bool
    trial_days: int
    plans: list[PlanInfo]


class PlanPaymentOut(BaseModel):
    id: int
    plan: str
    months: int
    amount: int
    reference: str
    status: Literal["waiting", "confirmed", "declined"]
    created_at: datetime
    covers_until: date | None = None


class PracticePlanOut(PlansOut):
    plan: str  # in force today
    trial_until: date | None = None  # only while the trial is what counts
    paid_until: date | None = None
    therapists_now: int = 0
    upi_id: str = ""
    payments: list[PlanPaymentOut] = []


class PlanPayIn(BaseModel):
    plan: Paid
    months: Literal[1, 12]
    reference: str = Field(min_length=4, max_length=40, pattern=r"^[A-Za-z0-9/-]+$")


class AdminPlanPayment(PlanPaymentOut):
    practice: str


class AdminPlanPayments(BaseModel):
    items: list[AdminPlanPayment]


class DecideIn(BaseModel):
    arrived: bool


def price_of(plan: str, months: int) -> int:
    return PLANS[plan].price * (YEAR_COSTS if months == 12 else months)


def _infos() -> list[PlanInfo]:
    return [PlanInfo(key=k, name=p.name, price=p.price, year=price_of(k, 12), therapists=p.therapists, extras=p.extras) for k, p in PLANS.items()] if upi_id() else []


@router.get("/plans", response_model=PlansOut)
def plans() -> PlansOut:
    return PlansOut(on=bool(upi_id()), trial_days=TRIAL_DAYS, plans=_infos())


def _payment(r: PlanPayment) -> PlanPaymentOut:
    return PlanPaymentOut(id=r.id, plan=PLANS[r.plan].name, months=r.months, amount=r.amount, reference=r.reference, status=cast(Literal["waiting", "confirmed", "declined"], r.status),
                          created_at=r.created_at, covers_until=r.covers_until)


def _look(db: Session, practice_id: int) -> PracticePlanOut:
    if not upi_id():
        return PracticePlanOut(on=False, trial_days=TRIAL_DAYS, plans=[], plan="clinic")
    with system_privileges(db):
        row = _row(db, practice_id)
        db.commit()
        team = db.scalar(select(func.count(TherapistProfile.id)).where(TherapistProfile.practice_id == practice_id, TherapistProfile.left_practice_at.is_(None))) or 0
        paid = row.paid_until is not None and _today() <= row.paid_until + timedelta(days=GRACE_DAYS)
        return PracticePlanOut(on=True, trial_days=TRIAL_DAYS, plans=_infos(), plan=_in_force(row), trial_until=row.trial_until if not paid and _today() <= row.trial_until else None,
                               paid_until=row.paid_until, therapists_now=team, upi_id=upi_id(),
                               payments=[_payment(r) for r in db.scalars(select(PlanPayment).where(PlanPayment.practice_id == practice_id).order_by(PlanPayment.id.desc()).limit(24))])


@router.get("/owner/practices/{practice_id}/plan", response_model=PracticePlanOut)
def my_plan(practice_id: int, db: Session = Depends(get_db), user: User = Depends(owner)) -> PracticePlanOut:
    return _look(db, _own_practice(db, practice_id, user).id)


class PayLink(BaseModel):
    amount: int
    upi_link: str


@router.get("/owner/practices/{practice_id}/plan/pay", response_model=PayLink)
def pay_link(practice_id: int, plan: Paid, months: Literal["1", "12"], db: Session = Depends(get_db), user: User = Depends(owner)) -> PayLink:
    _own_practice(db, practice_id, user)
    if not upi_id():
        raise HTTPException(status_code=409, detail="No plan is needed at the moment")
    amount = price_of(plan, int(months))
    return PayLink(amount=amount, upi_link=f"upi://pay?pa={quote(upi_id(), safe='@')}&pn=Saarthi&am={amount / 100:.2f}&cu=INR&tn={quote(f'Plan P{practice_id}')}")


@router.post("/owner/practices/{practice_id}/plan", response_model=PracticePlanOut)
def pay_for_plan(practice_id: int, payload: PlanPayIn, db: Session = Depends(get_db), user: User = Depends(owner)) -> PracticePlanOut:
    """The owner's word that they paid. The plan starts when an admin has seen the money."""
    practice = _own_practice(db, practice_id, user)
    if not upi_id():
        raise HTTPException(status_code=409, detail="No plan is needed at the moment")
    row = PlanPayment(practice_id=practice.id, plan=payload.plan, months=payload.months, amount=price_of(payload.plan, payload.months), reference=payload.reference.upper(), status="waiting")
    db.add(row)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="A payment is already being checked, or this transaction number was used before") from exc
    db.add(AuditLog(action="practice.plan_payment", actor_id=user.id, entity_type="practice", entity_id=practice.id, details={"plan": payload.plan, "months": payload.months}))
    with system_privileges(db):
        for admin in db.scalars(select(User.id).where(User.role == UserRole.admin, User.is_active.is_(True))).all():
            notify_user(db, admin, "plan_payment", "/admin/plans")
        db.commit()
    return _look(db, practice.id)


# ---------- admin ----------

@router.get("/admin/plan-payments", response_model=AdminPlanPayments)
def plan_payments(db: Session = Depends(get_db), _: User = Depends(admin_only)) -> AdminPlanPayments:
    with system_privileges(db):
        rows = db.execute(select(PlanPayment, Practice.name).join(Practice, Practice.id == PlanPayment.practice_id).order_by((PlanPayment.status == "waiting").desc(), PlanPayment.id.desc()).limit(200)).all()
        return AdminPlanPayments(items=[AdminPlanPayment(practice=name, **_payment(r).model_dump()) for r, name in rows])


def _add_months(day: date, months: int) -> date:
    y, m = divmod(day.month - 1 + months, 12)
    return date(day.year + y, m + 1, min(day.day, monthrange(day.year + y, m + 1)[1]))


def extend(row: PracticePlan, plan: str, months: int, today: date) -> date:
    """Days already paid for are never lost: on the same plan they are added, on another one they count at their value."""
    left = max((row.paid_until - today).days, 0) if row.paid_until else 0
    if not row.paid_until and row.trial_until > today:
        left = (row.trial_until - today).days  # paying early does not cut the trial short
    elif row.plan != plan and left:
        left = left * PLANS[row.plan].price // PLANS[plan].price
    row.plan, row.paid_until = plan, _add_months(today, months) + timedelta(days=left)
    return row.paid_until


@router.post("/admin/plan-payments/{payment_id}", response_model=AdminPlanPayments)
def decide_plan_payment(payment_id: int, payload: DecideIn, db: Session = Depends(get_db), user: User = Depends(admin_only)) -> AdminPlanPayments:
    with system_privileges(db):
        row = db.scalar(select(PlanPayment).where(PlanPayment.id == payment_id).with_for_update())
        if row is None:
            raise HTTPException(status_code=404, detail="Payment not found")
        if row.status != "waiting":
            raise HTTPException(status_code=409, detail="This payment was already decided")
        row.status, row.decided_at = "confirmed" if payload.arrived else "declined", datetime.now(timezone.utc)
        if payload.arrived:
            row.covers_until = extend(_row(db, row.practice_id), row.plan, row.months, _today())
        db.add(AuditLog(action="practice.plan_confirm" if payload.arrived else "practice.plan_decline", actor_id=user.id, entity_type="practice", entity_id=row.practice_id, details={"payment_id": row.id}))
        notify_user(db, db.get_one(Practice, row.practice_id).owner_id, "plan_started" if payload.arrived else "plan_declined", "/owner/plan")
        db.commit()
    return plan_payments(db, user)


def remind_ending() -> int:
    """Once a day: a week before a paid plan or the trial ends, and on its last day."""
    if not upi_id():
        return 0
    days = [_today(), _today() + timedelta(days=7)]
    with SessionLocal() as db:
        owners = db.scalars(select(Practice.owner_id).join(PracticePlan, PracticePlan.practice_id == Practice.id).where(func.coalesce(PracticePlan.paid_until, PracticePlan.trial_until).in_(days))).all()
        for uid in owners:
            notify_user(db, uid, "plan_ending", "/owner/plan")
        db.commit()
        return len(owners)
