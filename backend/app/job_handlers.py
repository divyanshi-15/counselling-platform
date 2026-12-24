"""Job handlers. Imported by both the API (so `enqueue` knows the kinds) and the worker (so it can run them).
Every handler is idempotent: delivery is at-least-once and a crashed run is started again from the top."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select

from backend.app import erasure, jobs, notetaker
from backend.app.db import SessionLocal
from backend.app.jobs import job_handler
from backend.app.models import TherapistProfile, TherapySession, User

log = logging.getLogger(__name__)


@job_handler("launch.run")
def launch_run(payload: dict) -> None:
    from backend.app import launch_flow

    launch_flow.execute_run(payload["run_id"], payload["practice_id"], payload["user_id"])


@job_handler("rag.index_session")
def index_session(payload: dict) -> None:
    """Re-embed a session's notes from the database, so the newest notes always win however many jobs queued up."""
    from backend.app import rag

    with SessionLocal() as db:
        session = db.get(TherapySession, payload["session_id"])
        therapist = db.get(User, session.therapist_user_id) if session else None
        if session is None or therapist is None:
            return  # deleted since it was queued
        rag.index_session_notes(db, therapist, session.client_id, session.id, session.raw_notes)
        db.commit()


@job_handler("monitor.therapist")
def monitor_therapist(payload: dict) -> None:
    from backend.app.agents import monitor

    with SessionLocal() as db:
        therapist = db.get(User, payload["therapist_id"])
        if therapist is not None:
            monitor.run_overnight_check(db, therapist)


@job_handler("reminders.run")
def reminders_run(payload: dict) -> None:
    from backend.app import reminders, session_reminders

    with SessionLocal() as db:
        log.info("reminders sent: %s", reminders.run_reminders(db) | {"invoice": session_reminders.invoice_reminders(db)})


@job_handler("reminders.sessions")
def session_reminders_run(payload: dict) -> None:
    from backend.app import groups, session_reminders, waitlist  # noqa: F401  (groups adds its meetings to the reminders)

    with SessionLocal() as db:
        log.info("session reminders: %s, waiting clients told: %s", session_reminders.session_reminders(db), waitlist.tell_waiting_clients(db))


# ---------- scheduled fan-out (called by the worker's cron) ----------

def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def enqueue_nightly(day: str | None = None) -> int:
    """One overnight-check job per therapist. The key includes the date, so however many workers or restarts fire this,
    each therapist is checked once per day."""
    day = day or _today()
    with SessionLocal() as db:
        rows = db.execute(select(User.id, TherapistProfile.practice_id).join(TherapistProfile, TherapistProfile.user_id == User.id)).all()
    for user_id, practice_id in rows:
        jobs.enqueue("monitor.therapist", {"therapist_id": user_id}, practice_id=practice_id, user_id=user_id,
                     idempotency_key=f"monitor:{user_id}:{day}")
    return len(rows)


def enqueue_session_reminders(now: datetime | None = None) -> None:
    """The key is the five-minute window, so several workers do not repeat the work."""
    now = now or datetime.now(timezone.utc)
    jobs.enqueue("reminders.sessions", {}, idempotency_key=f"session-reminders:{int(now.timestamp()) // 300}")


def enqueue_reminders(day: str | None = None) -> None:
    jobs.enqueue("reminders.run", {}, idempotency_key=f"reminders:{day or _today()}")
