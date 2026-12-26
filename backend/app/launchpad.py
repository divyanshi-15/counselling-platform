"""Going online, step by step: what a practice has done and what is left, worked out from its real state. No client data."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth import require_roles
from backend.app.billing import _own_practice
from backend.app.db import get_db, system_privileges
from backend.app.gateway import gateway_for
from backend.app.models import (
    AuditLog,
    AvailabilitySlot,
    Booking,
    ClientInvite,
    Practice,
    PracticeInvite,
    PracticeStaff,
    Programme,
    TherapistProfile,
    User,
    UserMfa,
    UserRole,
)
from backend.app.practice_setup import _checklist
from backend.app.schemas import BaseModel

router = APIRouter(tags=["launchpad"])


class Step(BaseModel):
    key: str  # profile | verified | published | team | hours | payments | clients | address | companies
    done: bool
    waiting: bool = False  # somebody else's turn
    optional: bool = False
    link: str | None = None  # None: a therapist does this one


class LaunchpadOut(BaseModel):
    steps: list[Step]
    done: int  # of the steps every practice needs
    total: int


class SafetyRules(BaseModel):
    two_step_required: bool


class SafetyRulesOut(SafetyRules):
    team: int  # therapists and front desk it applies to
    ready: int  # of them, how many have it on already


def _rules(db: Session, p: Practice) -> SafetyRulesOut:
    with system_privileges(db):
        on, team = db.execute(select(func.count(UserMfa.confirmed_at), func.count(TherapistProfile.id)).select_from(TherapistProfile).outerjoin(UserMfa, UserMfa.user_id == TherapistProfile.user_id)
                              .where(TherapistProfile.practice_id == p.id, TherapistProfile.left_practice_at.is_(None))).one()
        desk_on, desk = db.execute(select(func.count(UserMfa.confirmed_at), func.count(PracticeStaff.id)).select_from(PracticeStaff).outerjoin(UserMfa, UserMfa.user_id == PracticeStaff.user_id)
                                   .where(PracticeStaff.practice_id == p.id, PracticeStaff.status == "active")).one()
        on, team = on + desk_on, team + desk
    return SafetyRulesOut(two_step_required=p.two_step_required, team=team, ready=on)


@router.get("/owner/practices/{practice_id}/safety", response_model=SafetyRulesOut)
def safety_rules(practice_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.practice_owner))) -> SafetyRulesOut:
    return _rules(db, _own_practice(db, practice_id, user))


@router.put("/owner/practices/{practice_id}/safety", response_model=SafetyRulesOut)
def set_safety_rules(practice_id: int, payload: SafetyRules, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.practice_owner))) -> SafetyRulesOut:
    p = _own_practice(db, practice_id, user)
    if payload.two_step_required and db.scalar(select(UserMfa.id).where(UserMfa.user_id == user.id, UserMfa.confirmed_at.is_not(None))) is None:
        raise HTTPException(status_code=409, detail="Turn on two-step login for your own account first, under Account")
    if p.two_step_required != payload.two_step_required:
        p.two_step_required = payload.two_step_required
        db.add(AuditLog(action="practice.two_step_rule", actor_id=user.id, entity_type="practice", entity_id=p.id, details={"required": payload.two_step_required}))
        db.commit()
    return _rules(db, p)


@router.get("/owner/practices/{practice_id}/launchpad", response_model=LaunchpadOut)
def launchpad(practice_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.practice_owner))) -> LaunchpadOut:
    p, now, setup = _own_practice(db, practice_id, user), datetime.now(timezone.utc), f"/owner/setup/{practice_id}"
    with system_privileges(db):  # only yes or no leaves this block
        def some(q) -> bool:
            return db.scalar(q.limit(1)) is not None

        team = [TherapistProfile.practice_id == p.id, TherapistProfile.verified.is_(True), TherapistProfile.left_practice_at.is_(None)]
        has_team = some(select(TherapistProfile.id).where(*team))
        steps = [
            Step(key="profile", done=p.verified or not _checklist(db, p), link=setup),
            Step(key="verified", done=p.verified, waiting=p.verification_status == "submitted", link=setup),
            Step(key="published", done=p.status == "published", link=setup),
            Step(key="team", done=has_team, waiting=not has_team and (some(select(TherapistProfile.id).where(TherapistProfile.practice_id == p.id, TherapistProfile.left_practice_at.is_(None)))
                                                                      or some(select(PracticeInvite.id).where(PracticeInvite.practice_id == p.id, PracticeInvite.status == "pending", PracticeInvite.expires_at > now))), link=setup),
            Step(key="hours", done=some(select(AvailabilitySlot.id).join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id).where(
                *team, AvailabilitySlot.withdrawn_at.is_(None), AvailabilitySlot.starts_at > now, AvailabilitySlot.starts_at < now + timedelta(days=30)))),
            Step(key="payments", done=bool((p.billing or {}).get("upi_id")) or gateway_for(p) is not None, link="/owner/payments"),
            Step(key="clients", done=some(select(Booking.id).where(Booking.practice_id == p.id)) or some(select(ClientInvite.id).where(ClientInvite.practice_id == p.id))),
            Step(key="address", done=p.domain_live_at is not None, optional=True, link="/owner/web-address"),
            Step(key="companies", done=some(select(Programme.id).where(Programme.practice_id == p.id)), optional=True, link="/owner/companies"),
        ]
    needed = [s for s in steps if not s.optional]
    return LaunchpadOut(steps=steps, done=sum(s.done for s in needed), total=len(needed))
