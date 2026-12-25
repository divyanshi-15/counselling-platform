"""Background jobs: a Postgres `jobs` row per job (status, attempts, errors) delivered through Arq on Redis (docs/adr/0002).

Guarantees: at-least-once delivery, so handlers must be idempotent; bounded retries with exponential backoff and jitter;
a job that exhausts its tries becomes `dead` (the dead-letter state, visible to admins, requeueable). If Redis is down at
enqueue time the row stays `queued` and the worker's sweeper delivers it later, so enqueueing never fails a request.
Payloads carry identifiers only; handlers load content from the database."""
from __future__ import annotations

import asyncio
import logging
import os
import random
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

from arq.connections import RedisSettings, create_pool
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from backend.app.db import SessionLocal
from backend.app.models import Job
from backend.app.redis_client import redis_url
from backend.app.safety import redact_reason

log = logging.getLogger(__name__)
JOB_FUNCTION = "run_job"
JOB_TIMEOUT_SECONDS = 300

HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any] | None]] = {}


TIMEOUTS: dict[str, int] = {}  # seconds, for the few kinds that need longer than JOB_TIMEOUT_SECONDS


def job_handler(kind: str, *, timeout: int | None = None):
    """Register a function(payload) -> None as the handler for a job kind."""
    def register(fn):
        if timeout:
            TIMEOUTS[kind] = timeout
        HANDLERS[kind] = fn
        return fn
    return register


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _check_payload(value: Any, depth: int = 0) -> None:
    """Identifiers and small flags only: no free text can ride along in a job."""
    if depth > 3:
        raise ValueError("job payload is nested too deeply")
    if value is None or isinstance(value, (bool, int, float)):
        return
    if isinstance(value, str):
        if len(value) > 64:
            raise ValueError("job payload strings are limited to 64 characters; pass an id and load the content in the handler")
        return
    if isinstance(value, (list, tuple)):
        for v in value:
            _check_payload(v, depth + 1)
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError("job payload keys must be strings")
            _check_payload(v, depth + 1)
        return
    raise ValueError(f"job payload value of type {type(value).__name__} is not allowed")


def backoff_seconds(attempt: int) -> float:
    """Exponential with +-20% jitter: base, 2x, 4x ... capped at 15 minutes. JOBS_BACKOFF_BASE_SECONDS=0 disables (tests)."""
    base = float(os.getenv("JOBS_BACKOFF_BASE_SECONDS", "5"))
    delay = min(base * (2 ** max(attempt - 1, 0)), 900.0)
    return delay * random.uniform(0.8, 1.2)


def _redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(redis_url())


DELIVERY_SECONDS = 1.5  # somebody is waiting for their page; the sweeper delivers whatever could not be handed over in time


def arq_id(job_id: int) -> str:
    return f"job:{job_id}"


async def _deliver(job_id: int, defer_seconds: float = 0) -> bool:
    quick = replace(_redis_settings(), conn_timeout=1, conn_retries=0)
    pool = await create_pool(quick, default_queue_name=os.getenv("JOBS_QUEUE", "arq:queue"))
    try:
        # Same _job_id twice is a no-op, which is what makes redelivery by the sweeper safe.
        await pool.enqueue_job(JOB_FUNCTION, job_id, _job_id=arq_id(job_id), _defer_by=defer_seconds or None)
        return True
    finally:
        await pool.aclose()  # type: ignore[attr-defined]


def deliver(job_id: int, defer_seconds: float = 0) -> bool:
    """Hand a job to Redis. False (never raises) when Redis is unconfigured or unreachable; the sweeper retries later."""
    if not redis_url():
        return False
    try:
        return asyncio.run(asyncio.wait_for(_deliver(job_id, defer_seconds), DELIVERY_SECONDS))
    except Exception:
        log.warning("job %s not delivered to Redis; the sweeper will retry", job_id)
        return False


def enqueue(kind: str, payload: dict[str, Any] | None = None, *, practice_id: int | None = None, user_id: int | None = None,
            max_tries: int = 5, idempotency_key: str | None = None, defer_seconds: float = 0) -> Job:
    """Record a job and hand it to the queue. Same idempotency_key returns the existing job."""
    if kind not in HANDLERS:
        raise ValueError(f"no handler registered for job kind '{kind}'")
    payload = payload or {}
    _check_payload(payload)
    with SessionLocal() as db:
        if idempotency_key:
            existing = db.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
            if existing is not None:
                return existing
        job = Job(kind=kind, payload=payload, practice_id=practice_id, user_id=user_id, max_tries=max_tries,
                  idempotency_key=idempotency_key)
        db.add(job)
        try:
            db.commit()
        except IntegrityError:  # a parallel request with the same key won the race
            db.rollback()
            return db.scalars(select(Job).where(Job.idempotency_key == idempotency_key)).one()
        db.refresh(job)
    if os.getenv("JOBS_INLINE") == "1":  # the test suite: run the job now, in this process, and surface its errors
        run_inline(job.id)
    else:
        deliver(job.id, defer_seconds)
    with SessionLocal() as db:
        return db.get(Job, job.id)  # type: ignore[return-value]


# ---------- worker side ----------

def claim(job_id: int) -> Job | None:
    """Atomically move queued/retrying -> running. None when the job is gone, finished, dead or already running."""
    with SessionLocal() as db:
        got = db.execute(
            update(Job).where(Job.id == job_id, Job.status.in_(("queued", "retrying")))
            .values(status="running", attempts=Job.attempts + 1, started_at=_now(), updated_at=_now()).returning(Job.id)
        ).first()
        db.commit()
        return db.get(Job, job_id) if got else None


def finish(job_id: int) -> None:
    with SessionLocal() as db:
        db.execute(update(Job).where(Job.id == job_id).values(status="succeeded", finished_at=_now(), updated_at=_now(), last_error=None))
        db.commit()


def release(job_id: int) -> None:
    """The worker is being stopped in the middle of this job: put it back, so it does not wait to be found abandoned."""
    with SessionLocal() as db:
        db.execute(update(Job).where(Job.id == job_id, Job.status == "running").values(status="queued", updated_at=_now()))
        db.commit()


def forget_old(days: int = 30) -> int:
    with SessionLocal() as db:
        gone = db.execute(delete(Job).where(Job.status == "succeeded", Job.finished_at < _now() - timedelta(days=days)).returning(Job.id)).all()
        db.commit()
        return len(gone)


def fail(job_id: int, error: BaseException) -> float | None:
    """Record a failure. Returns the delay in seconds before the next try, or None when the job is now dead."""
    message = f"{type(error).__name__}: {redact_reason(error, 300)}"
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None:
            return None
        job.last_error, job.updated_at = message, _now()
        if job.attempts >= job.max_tries:
            job.status, job.dead_at, job.finished_at = "dead", _now(), _now()
            db.commit()
            log.error("job %s (%s) is dead after %s tries", job.id, job.kind, job.attempts)
            return None
        job.status = "retrying"
        db.commit()
        return backoff_seconds(job.attempts)


def run_inline(job_id: int) -> None:
    """Run a job to completion in this process (JOBS_INLINE=1). No retries: a failure is recorded and raised."""
    job = claim(job_id)
    if job is None:
        return
    try:
        HANDLERS[job.kind](dict(job.payload))
    except Exception as exc:
        fail(job_id, exc)
        raise
    finish(job_id)


def requeue(job_id: int) -> Job | None:
    """Admin action: give a dead (or failed) job a fresh set of tries."""
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None or job.status not in ("dead", "retrying"):
            return job
        job.status, job.attempts, job.dead_at, job.finished_at, job.updated_at = "queued", 0, None, None, _now()
        db.commit()
    deliver(job_id)
    with SessionLocal() as db:
        return db.get(Job, job_id)


def stale_job_ids(*, queued_after: timedelta = timedelta(minutes=2)) -> list[int]:
    """Jobs the sweeper should hand to Redis again: queued or retrying for a while, or `running` far past the timeout
    (the worker died mid-job)."""
    now = _now()
    with SessionLocal() as db:
        waiting = db.scalars(select(Job.id).where(Job.status.in_(("queued", "retrying")), Job.updated_at < now - queued_after)).all()
        running = db.execute(select(Job.id, Job.kind, Job.updated_at).where(
            Job.status == "running", Job.updated_at < now - timedelta(seconds=JOB_TIMEOUT_SECONDS + 60))).all()
        orphaned = [i for i, kind, at in running if at < now - timedelta(seconds=TIMEOUTS.get(kind, JOB_TIMEOUT_SECONDS) + 60)]
        if orphaned:
            # A job that takes the worker down with it every time is given up, like one that fails every time.
            dead = db.scalars(update(Job).where(Job.id.in_(orphaned), Job.attempts >= Job.max_tries).values(
                status="dead", dead_at=now, finished_at=now, updated_at=now, last_error="The worker stopped while running this job").returning(Job.id)).all()
            orphaned = [i for i in orphaned if i not in dead]
            db.execute(update(Job).where(Job.id.in_(orphaned)).values(status="queued", updated_at=now))
            db.commit()
            if dead:
                log.error("jobs given up after stopping the worker each time: %s", list(dead))
    return [*waiting, *orphaned]
