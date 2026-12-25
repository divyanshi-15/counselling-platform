"""Transactional outbox for everything that leaves the system: email and DNS writes (docs/adr/0002).

Write the event in the same transaction as the change that causes it (`add`), commit, then `dispatch` it. If the process
dies between commit and send, or the provider is down, the event stays `pending` and the worker's relay sends it later,
so nothing is lost. Each idempotency key is one event, so callers cannot queue a message twice.

Delivery is at-least-once: if a process dies after the provider accepted a message but before we recorded it, the relay
sends it again (SMTP cannot do better). Final states scrub the payload so bodies and one-time links are not kept."""
from __future__ import annotations

import logging
import os
import random
import smtplib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.db import SessionLocal
from backend.app.models import OutboxEvent
from backend.app.safety import redact_reason

log = logging.getLogger(__name__)
SENDING_LEASE = timedelta(minutes=5)


@dataclass(frozen=True)
class Result:
    state: str  # sent | not_configured | retry | dead
    error: str | None = None


SENDERS: dict[str, Callable[[dict[str, Any]], Result]] = {}
# Called after an event reaches a final state, so the row that caused it can show the outcome: ref_type -> fn(ref_id, status)
ON_FINAL: dict[str, Callable[[int, str], None]] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def sender(kind: str):
    def register(fn):
        SENDERS[kind] = fn
        return fn
    return register


def backoff_seconds(attempt: int) -> float:
    base = float(os.getenv("OUTBOX_BACKOFF_BASE_SECONDS", "30"))
    return min(base * (2 ** max(attempt - 1, 0)), 3600.0) * random.uniform(0.8, 1.2)


def add(db: Session, kind: str, idempotency_key: str, payload: dict[str, Any], *, ref_type: str | None = None,
        ref_id: int | None = None, auto_retry: bool = True, max_tries: int = 6) -> OutboxEvent:
    """Stage an event in the caller's transaction (no commit). The same key returns the existing event."""
    if kind not in SENDERS:
        raise ValueError(f"no sender registered for outbox kind '{kind}'")
    existing = db.scalar(select(OutboxEvent).where(OutboxEvent.idempotency_key == idempotency_key))
    if existing is not None:
        return existing
    event = OutboxEvent(kind=kind, idempotency_key=idempotency_key, payload=payload, ref_type=ref_type, ref_id=ref_id,
                        auto_retry=auto_retry, max_tries=max_tries)
    db.add(event)
    db.flush()
    return event


def _claim(event_id: int, *, force: bool) -> OutboxEvent | None:
    now = _now()
    cond = [OutboxEvent.id == event_id, OutboxEvent.status == "pending"]
    if not force:
        cond.append((OutboxEvent.next_attempt_at.is_(None)) | (OutboxEvent.next_attempt_at <= now))
    with SessionLocal() as db:
        got = db.execute(update(OutboxEvent).where(*cond).values(status="sending", attempts=OutboxEvent.attempts + 1, updated_at=now)
                         .returning(OutboxEvent.id)).first()
        db.commit()
        return db.get(OutboxEvent, event_id) if got else None


def _final(event_id: int, status: str, error: str | None) -> None:
    with SessionLocal() as db:
        event = db.get(OutboxEvent, event_id)
        if event is None:
            return
        event.status, event.last_error, event.updated_at = status, error, _now()
        event.payload = {"kind": event.kind, "scrubbed": True}
        event.next_attempt_at = None
        if status == "sent":
            event.sent_at = _now()
        ref = (event.ref_type, event.ref_id)
        db.commit()
    hook = ON_FINAL.get(ref[0] or "")
    if hook and ref[1] is not None:
        try:
            hook(ref[1], status)
        except Exception:
            log.exception("outbox final hook failed for event %s", event_id)


def dispatch(event_id: int, *, force: bool = False) -> str:
    """Try to send one event now. Returns its status afterwards (sent, not_configured, pending, dead).
    `force` ignores the retry delay (an explicit, user-driven attempt)."""
    event = _claim(event_id, force=force)
    if event is None:
        with SessionLocal() as db:
            current = db.get(OutboxEvent, event_id)
            return current.status if current else "missing"
    fn = SENDERS[event.kind]
    try:
        result = fn(dict(event.payload))
    except Exception as exc:  # a sender bug must not lose the event
        result = Result("retry", f"{type(exc).__name__}: {redact_reason(exc, 200)}")
    if result.state in ("sent", "not_configured"):
        _final(event_id, result.state, None)
        return result.state
    if result.state == "dead" or (event.auto_retry and event.attempts >= event.max_tries):
        _final(event_id, "dead", result.error)
        return "dead"
    with SessionLocal() as db:
        db.execute(update(OutboxEvent).where(OutboxEvent.id == event_id).values(
            status="pending", last_error=(result.error or "")[:300], updated_at=_now(),
            next_attempt_at=_now() + timedelta(seconds=backoff_seconds(event.attempts)) if event.auto_retry else None))
        db.commit()
    return "pending"


def email_status(status: str) -> str:
    """The word shown next to a message: sent | not_configured | failed (still retrying counts as failed until it sends)."""
    return status if status in ("sent", "not_configured") else "failed"


def last_error(event_id: int) -> str | None:
    with SessionLocal() as db:
        event = db.get(OutboxEvent, event_id)
        return event.last_error if event else None


def relay_due(limit: int = 50) -> int:
    """Send events that are due (retries, or ones whose process died before sending), and release stale `sending` leases.
    Only events marked auto_retry are sent here; user-driven ones (DNS) wait for the user to try again."""
    now = _now()
    with SessionLocal() as db:
        db.execute(update(OutboxEvent).where(OutboxEvent.status == "sending", OutboxEvent.updated_at < now - SENDING_LEASE)
                   .values(status="pending", updated_at=now - SENDING_LEASE - timedelta(minutes=1)))
        db.commit()
        ids = db.scalars(select(OutboxEvent.id).where(
            OutboxEvent.status == "pending", OutboxEvent.auto_retry.is_(True),
            (OutboxEvent.next_attempt_at.is_(None)) | (OutboxEvent.next_attempt_at <= now),
            OutboxEvent.updated_at <= now - timedelta(seconds=float(os.getenv("OUTBOX_RELAY_MIN_AGE_SECONDS", "10"))))
            .order_by(OutboxEvent.id).limit(limit)).all()
    return sum(1 for i in ids if dispatch(i) == "sent")


# ---------- senders ----------

def _smtp_transport() -> smtplib.SMTP:
    host, port = os.getenv("SMTP_HOST", ""), int(os.getenv("SMTP_PORT") or "587")
    mode = (os.getenv("SMTP_SECURE") or {465: "ssl", 587: "starttls"}.get(port, "none")).lower()
    if mode == "ssl":
        return smtplib.SMTP_SSL(host, port, timeout=10)
    connection = smtplib.SMTP(host, port, timeout=10)
    if mode == "starttls":
        connection.starttls()
    return connection


@sender("email")
def send_email_event(payload: dict[str, Any]) -> Result:
    """payload: to, subject, body, optional reply_to. SMTP settings come from the environment, never from the payload."""
    host, to = os.getenv("SMTP_HOST"), payload.get("to")
    if not host or not to:
        return Result("not_configured")
    user, password = os.getenv("SMTP_USER"), os.getenv("SMTP_PASS")
    message = EmailMessage()
    message["Subject"] = " ".join(str(payload["subject"]).split())[:150]
    message["From"] = os.getenv("SMTP_FROM") or user or to
    message["To"] = to
    if payload.get("reply_to"):
        message["Reply-To"] = payload["reply_to"]
    message.set_content(str(payload["body"]))
    try:
        with _smtp_transport() as connection:
            if user and password:
                connection.login(user, password)
            connection.send_message(message)
    except smtplib.SMTPRecipientsRefused:
        return Result("dead", "recipient refused")
    except smtplib.SMTPResponseException as exc:
        return Result("dead" if exc.smtp_code >= 550 else "retry", f"SMTP {exc.smtp_code}")
    except Exception as exc:  # network, TLS, auth: try again later
        log.warning("outbox email failed: %s", type(exc).__name__)
        return Result("retry", type(exc).__name__)
    return Result("sent")


@sender("dns")
def apply_dns_event(payload: dict[str, Any]) -> Result:
    """payload: domain, records. The provider (GoDaddy) writes only when GODADDY_ALLOW_DNS_WRITE=1, checked by the caller."""
    from backend.app import domains

    try:
        domains.get_provider().apply_records(payload["domain"], [domains.DnsRecord(**r) for r in payload["records"]])
    except domains.DnsWriteError as exc:
        return Result("retry", str(exc))
    return Result("sent")
