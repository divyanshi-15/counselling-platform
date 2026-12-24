"""Reviews. Only someone who has had a session can write one. The therapist sees it without a name; the public sees it only if the
client asked for that and an admin has checked it. A therapist cannot hide or change a review."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth import require_roles
from backend.app.bookings import CANCELLED, public_therapist_query
from backend.app.clinical import raise_risk_alert, scan_client_text
from backend.app.db import get_db, system_privileges
from backend.app.models import AuditLog, AvailabilitySlot, Booking, Review, TherapistProfile, User, UserRole
from backend.app.notifications import notify_user
from backend.app.ratelimit import client_rate_limit
from backend.app.safety import crisis_message
from backend.app.schemas import BaseModel

router = APIRouter(tags=["reviews"])
client_only, admin_only = require_roles(UserRole.client), require_roles(UserRole.admin)


class ReviewWriteIn(BaseModel):
    stars: int = Field(ge=1, le=5)
    text: str = Field(default="", max_length=1500)
    public: bool = False


class MyReviewOut(BaseModel):
    can_review: bool
    stars: int | None = None
    text: str | None = None
    status: str | None = None


class ReviewSavedOut(BaseModel):
    status: str  # saved | crisis
    message: str | None = None


class ReviewItem(BaseModel):
    id: int
    stars: int
    text: str
    month: str  # no exact date: it could point to who wrote it
    status: str


class ReviewListOut(BaseModel):
    items: list[ReviewItem]
    average: float | None = None


class ReviewQueueItem(ReviewItem):
    therapist: str


class ReviewQueueOut(BaseModel):
    items: list[ReviewQueueItem]


class DecisionIn(BaseModel):
    decision: Literal["published", "declined"]


def _item(r: Review) -> ReviewItem:
    return ReviewItem(id=r.id, stars=r.stars, text=r.text, month=r.created_at.strftime("%Y-%m"), status=r.status)


def _had_session(db: Session, client_id: int, therapist_user_id: int) -> bool:
    return db.scalar(select(Booking.id).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id).join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id).where(
        Booking.client_id == client_id, Booking.status != CANCELLED, TherapistProfile.user_id == therapist_user_id, AvailabilitySlot.ends_at < datetime.now(timezone.utc)).limit(1)) is not None


def recount(db: Session, therapist_user_id: int) -> None:
    """The public rating is the average of the public reviews. Expects system privileges."""
    db.flush()
    average, count = db.execute(select(func.avg(Review.stars), func.count(Review.id)).where(Review.therapist_user_id == therapist_user_id, Review.status == "published")).one()
    profile = db.scalar(select(TherapistProfile).where(TherapistProfile.user_id == therapist_user_id).with_for_update())
    if profile is not None:
        profile.rating, profile.review_count = round(float(average), 1) if count else None, count


def _therapist(db: Session, therapist_id: int, user: User) -> int:
    """The therapist's user id, if this client has had a session with them. Expects system privileges."""
    profile = db.get(TherapistProfile, therapist_id)
    if profile is None or not _had_session(db, user.id, profile.user_id):
        raise HTTPException(status_code=403, detail="You can write a review after your first session")
    return profile.user_id


@router.get("/therapists/{therapist_id}/reviews/mine", response_model=MyReviewOut)
def my_review(therapist_id: int, db: Session = Depends(get_db), user: User = Depends(client_only)) -> MyReviewOut:
    with system_privileges(db):  # past sessions may be at a practice that is no longer listed
        profile = db.get(TherapistProfile, therapist_id)
        if profile is None or not _had_session(db, user.id, profile.user_id):
            return MyReviewOut(can_review=False)
        row = db.scalar(select(Review).where(Review.client_id == user.id, Review.therapist_user_id == profile.user_id))
        return MyReviewOut(can_review=True) if row is None else MyReviewOut(can_review=True, stars=row.stars, text=row.text, status=row.status)


@router.put("/therapists/{therapist_id}/reviews/mine", dependencies=[Depends(client_rate_limit)], response_model=ReviewSavedOut)
def write_review(therapist_id: int, payload: ReviewWriteIn, db: Session = Depends(get_db), user: User = Depends(client_only)) -> ReviewSavedOut:
    hit = scan_client_text(payload.text)
    with system_privileges(db):  # the rating on the therapist's profile changes with it
        therapist = _therapist(db, therapist_id, user)
        db.execute(select(User.id).where(User.id == user.id).with_for_update())  # two taps, one review
        if hit is not None:  # answered, passed to the therapist, and not kept as a review
            raise_risk_alert(db, therapist_user_id=therapist, client_id=user.id, source="review", source_id=None, match=hit["match"], text=hit["text"])
            db.commit()
            return ReviewSavedOut(status="crisis", message=crisis_message(user.language))
        row = db.scalar(select(Review).where(Review.client_id == user.id, Review.therapist_user_id == therapist))
        if row is None:
            row = Review(client_id=user.id, therapist_user_id=therapist, stars=payload.stars, text="", status="private")
            db.add(row)
            notify_user(db, therapist, "review", "/therapist/profile")
        row.stars, row.text, row.status = payload.stars, payload.text.strip(), "waiting" if payload.public else "private"  # a changed review is checked again
        recount(db, therapist)
        db.commit()
    return ReviewSavedOut(status="saved")


@router.delete("/therapists/{therapist_id}/reviews/mine", response_model=MyReviewOut)
def delete_review(therapist_id: int, db: Session = Depends(get_db), user: User = Depends(client_only)) -> MyReviewOut:
    with system_privileges(db):
        therapist = _therapist(db, therapist_id, user)
        row = db.scalar(select(Review).where(Review.client_id == user.id, Review.therapist_user_id == therapist))
        if row is not None:
            db.delete(row)
            recount(db, therapist)
            db.commit()
    return MyReviewOut(can_review=True)


@router.get("/therapists/me/reviews", response_model=ReviewListOut)
def reviews_of_me(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.therapist))) -> ReviewListOut:
    rows = db.scalars(select(Review).where(Review.therapist_user_id == user.id).order_by(Review.id.desc())).all()
    return ReviewListOut(items=[_item(r) for r in rows], average=round(sum(r.stars for r in rows) / len(rows), 1) if rows else None)


@router.get("/therapists/{therapist_id}/reviews", response_model=ReviewListOut)
def public_reviews(therapist_id: int, db: Session = Depends(get_db)) -> ReviewListOut:
    row = public_therapist_query(db, therapist_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Therapist not found")
    profile = row[0]
    with system_privileges(db):  # published ones only, and never who wrote them
        rows = db.scalars(select(Review).where(Review.therapist_user_id == profile.user_id, Review.status == "published").order_by(Review.id.desc()).limit(50)).all()
        return ReviewListOut(items=[_item(r) for r in rows], average=profile.rating)


@router.get("/admin/reviews", response_model=ReviewQueueOut)
def reviews_to_check(db: Session = Depends(get_db), user: User = Depends(admin_only)) -> ReviewQueueOut:
    """Without the client's name or account: whether the words may be shown does not depend on who wrote them."""
    with system_privileges(db):
        rows = db.execute(select(Review, User.name).join(User, User.id == Review.therapist_user_id).where(Review.status == "waiting").order_by(Review.id).limit(100)).all()
        return ReviewQueueOut(items=[ReviewQueueItem(**_item(r).model_dump(), therapist=name or "") for r, name in rows])


@router.post("/admin/reviews/{review_id}", response_model=ReviewQueueOut)
def decide_review(review_id: int, payload: DecisionIn, db: Session = Depends(get_db), user: User = Depends(admin_only)) -> ReviewQueueOut:
    with system_privileges(db):
        row = db.scalar(select(Review).where(Review.id == review_id).with_for_update())
        if row is None or row.status == "private":
            raise HTTPException(status_code=404, detail="Review not found")
        if row.status == "waiting":
            row.status = payload.decision
            recount(db, row.therapist_user_id)
            db.add(AuditLog(action=f"review.{payload.decision}", actor_id=user.id, entity_type="review", entity_id=row.id, details={}))
            db.commit()
        elif row.status != payload.decision:
            raise HTTPException(status_code=409, detail="This review was already decided")
    return reviews_to_check(db, user)
