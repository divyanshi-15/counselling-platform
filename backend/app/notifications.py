"""The in-app notification list. Each entry says what kind of thing is waiting and links to it; it never carries clinical text."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.app.auth import get_current_user
from backend.app.db import get_db
from backend.app.models import Notification, User
from backend.app.reach import stage_push

router = APIRouter(tags=["notifications"])
KINDS = {"homework", "homework_done", "homework_feedback", "screening", "screening_done", "message", "session_booked", "session_changed",
         "session_cancelled", "invoice", "payment_reported", "payment_confirmed", "review", "resource",
         "session_soon", "invoice_due", "payment_online", "payment_twice", "refund",
         "slot_open", "group_joined", "group_change", "client_joined",
         "session_agenda", "session_feedback", "record_opened", "risk_alert",
         "audit_problem", "company_paid",
         "plan_payment", "plan_started", "plan_declined", "plan_ending", "calendar_broken"}


class NotificationItem(BaseModel):
    id: int
    kind: str
    link: str
    created_at: datetime
    read: bool


class NotificationsOut(BaseModel):
    unread: int
    items: list[NotificationItem]


def notify_user(db: Session, user_id: int, kind: str, link: str) -> None:
    """Add to the caller's transaction. An unread entry for the same thing is refreshed, not repeated."""
    if kind not in KINDS:
        raise ValueError(f"unknown notification kind '{kind}'")
    same = db.scalar(select(Notification).where(Notification.user_id == user_id, Notification.kind == kind, Notification.link == link,
                                                Notification.read_at.is_(None)))
    if same is not None:
        same.created_at = datetime.now(timezone.utc)
    else:
        db.add(Notification(user_id=user_id, kind=kind, link=link))
        stage_push(db, user_id)  # once per thing: nothing more buzzes until they have looked


def clear_notifications(db: Session, user_id: int, kind: str, link: str) -> None:
    """The person has seen the thing itself."""
    db.execute(update(Notification).where(Notification.user_id == user_id, Notification.kind == kind, Notification.link == link,
                                          Notification.read_at.is_(None)).values(read_at=datetime.now(timezone.utc)))


@router.get("/notifications", response_model=NotificationsOut)
def my_notifications(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> NotificationsOut:
    rows = db.scalars(select(Notification).where(Notification.user_id == user.id).order_by(Notification.created_at.desc()).limit(30)).all()
    unread = db.scalar(select(func.count(Notification.id)).where(Notification.user_id == user.id, Notification.read_at.is_(None))) or 0
    return NotificationsOut(unread=unread, items=[NotificationItem(id=r.id, kind=r.kind, link=r.link, created_at=r.created_at, read=r.read_at is not None) for r in rows])


@router.post("/notifications/read", response_model=NotificationsOut)
def mark_read(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> NotificationsOut:
    db.execute(update(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None)).values(read_at=datetime.now(timezone.utc)))
    db.commit()
    return my_notifications(db, user)
