"""A tamper-evident audit log (docs/adr/0009).

The database refuses to change or remove an entry. Behind that, the worker seals each new entry within a minute: a keyed
hash over the entry and the seal before it. Whoever gets around the first rule, even with full access to the database,
cannot make a matching seal without the app's key, so an entry that was edited, removed or slipped in between shows up in
the check. Removing the newest entries together with their seals shows up against a checkpoint: a short code that is
written to the server log every night and that an admin can copy and keep elsewhere."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from backend.app.auth import require_roles
from backend.app.crypto import active_key_id, derive_key
from backend.app.db import SessionLocal, get_db
from backend.app.models import AuditLog, AuditSeal, User, UserRole
from backend.app.notifications import notify_user
from backend.app.schemas import BaseModel

log = logging.getLogger(__name__)
router = APIRouter(tags=["admin"])
admin_only = require_roles(UserRole.admin)
START, PURPOSE = "start", "audit_log.seal"
BATCH = 1000


def _mac(key: bytes, before: str, number: int, row: AuditLog) -> str:
    at = row.created_at.astimezone(timezone.utc).isoformat()
    body = json.dumps([before, number, row.id, row.action, row.actor_id, row.entity_type, row.entity_id, row.details, row.note, at], sort_keys=True, ensure_ascii=False)
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def seal_new(limit: int = BATCH) -> int:
    """Seal what is not sealed yet, oldest first. One at a time across workers."""
    with SessionLocal() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(4604601)"))
        last = db.scalar(select(AuditSeal).order_by(AuditSeal.number.desc()).limit(1))
        number, before = (last.number, last.mac) if last else (0, START)
        key_id = active_key_id()
        rows = db.scalars(select(AuditLog).where(~select(AuditSeal.number).where(AuditSeal.audit_id == AuditLog.id).exists()).order_by(AuditLog.id).limit(limit)).all()
        for row in rows:
            number += 1
            before = _mac(derive_key(PURPOSE, key_id), before, number, row)
            db.add(AuditSeal(number=number, audit_id=row.id, key_id=key_id, mac=before))
        db.commit()
        return len(rows)


class LogCheckIn(BaseModel):
    checkpoint: str | None = Field(default=None, pattern=r"^\s*\d{1,9}-[0-9a-f]{24}\s*$")


class LogCheckOut(BaseModel):
    ok: bool
    sealed: int
    waiting: int  # written in the last moments, sealed within a minute
    checkpoint: str | None  # keep it somewhere else and compare later
    problem: str | None = None


def check(db: Session, checkpoint: str | None = None) -> LogCheckOut:
    before, count, problem, seen = START, 0, None, False
    want = checkpoint.strip() if checkpoint else None
    rows = db.execute(select(AuditSeal, AuditLog).outerjoin(AuditLog, AuditLog.id == AuditSeal.audit_id).order_by(AuditSeal.number).execution_options(yield_per=BATCH, populate_existing=True))
    for seal, row in rows:
        count += 1
        if seal.number != count:
            problem = f"Seal {count} is missing"
        elif row is None:
            problem = f"Entry {seal.audit_id} was removed"
        else:
            try:
                same = hmac.compare_digest(_mac(derive_key(PURPOSE, seal.key_id), before, seal.number, row), seal.mac)
                problem = None if same else f"Entry {row.id} is not what was sealed"
            except KeyError:
                problem = f"Entry {row.id} was sealed with key '{seal.key_id}', which is no longer in CLINICAL_KEYS"
        if problem:
            break
        before = seal.mac
        seen = seen or want == f"{count}-{seal.mac[:24]}"
    rows.close()
    if problem is None and want and not seen:
        problem = "The log no longer contains your checkpoint, so entries at the end were removed or replaced"
    waiting = db.scalar(select(func.count(AuditLog.id)).where(~select(AuditSeal.number).where(AuditSeal.audit_id == AuditLog.id).exists())) or 0
    return LogCheckOut(ok=problem is None, sealed=count, waiting=waiting, checkpoint=f"{count}-{before[:24]}" if count and problem is None else None, problem=problem)


def nightly_check() -> bool:
    """Tells every admin when something is wrong; leaves today's checkpoint in the server log."""
    with SessionLocal() as db:
        result = check(db)
        if result.ok:
            log.info("audit log intact, checkpoint %s", result.checkpoint)
            return True
        log.error("audit log check failed: %s", result.problem)
        for admin in db.scalars(select(User.id).where(User.role == UserRole.admin, User.is_active.is_(True))):
            notify_user(db, admin, "audit_problem", "/admin/activity")
        db.commit()
        return False


class ActivityItem(BaseModel):
    id: int
    action: str
    who: str
    about: str
    at: datetime
    sealed: bool


class ActivityOut(BaseModel):
    items: list[ActivityItem]
    more: bool


@router.get("/admin/activity", response_model=ActivityOut)
def activity(before: int | None = None, about: str | None = None, db: Session = Depends(get_db), _: User = Depends(admin_only)) -> ActivityOut:
    """Who did what, newest first. Clients are never named: that somebody is a client is itself private."""
    q = select(AuditLog, User.name, User.role, AuditSeal.number).outerjoin(User, User.id == AuditLog.actor_id).outerjoin(AuditSeal, AuditSeal.audit_id == AuditLog.id)
    if before:
        q = q.where(AuditLog.id < before)
    if about:
        q = q.where(AuditLog.action.startswith(about, autoescape=True))
    rows = db.execute(q.order_by(AuditLog.id.desc()).limit(51)).all()

    def who(name: str | None, role: str | None) -> str:
        return "A client" if role == UserRole.client else name or "An account that no longer exists"

    return ActivityOut(items=[ActivityItem(id=a.id, action=a.action, who=who(name, role), about=f"{a.entity_type.replace('_', ' ')} {a.entity_id}", at=a.created_at, sealed=n is not None)
                              for a, name, role, n in rows[:50]], more=len(rows) > 50)


@router.post("/admin/activity/check", response_model=LogCheckOut)
def check_activity(payload: LogCheckIn, db: Session = Depends(get_db), _: User = Depends(admin_only)) -> LogCheckOut:
    return check(db, payload.checkpoint)
