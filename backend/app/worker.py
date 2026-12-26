"""Arq worker: `arq backend.app.worker.WorkerSettings`. One Arq function runs every registered job kind, so retry,
backoff, status and dead-lettering live in one place (backend/app/jobs.py).

Handlers are synchronous (our SQLAlchemy code is), so each runs in a thread and the event loop stays free."""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import timedelta
from typing import Any

from arq import Retry, cron

from backend.app import audit, erasure, gateway, google_calendar, job_handlers, jobs, notetaker, outbox, plans
from backend.app.logging_config import configure_logging, end_context, start_context
from backend.app.redis_client import redis_url

configure_logging()
log = logging.getLogger(__name__)


async def run_job(ctx: dict[str, Any], job_id: int) -> None:
    job = await asyncio.to_thread(jobs.claim, job_id)
    if job is None:  # finished, dead, unknown or already running: delivering twice is harmless
        return
    token = start_context(job_id=job.id, job_kind=job.kind, practice_id=job.practice_id)
    try:
        await _run_claimed(job_id, job)
    finally:
        end_context(token)


async def _run_claimed(job_id: int, job: Any) -> None:
    handler = jobs.HANDLERS.get(job.kind)
    try:
        if handler is None:
            raise LookupError(f"no handler registered for job kind '{job.kind}'")
        await asyncio.wait_for(asyncio.to_thread(handler, dict(job.payload)), timeout=jobs.TIMEOUTS.get(job.kind, jobs.JOB_TIMEOUT_SECONDS))
    except asyncio.CancelledError:  # a deploy or a restart; arq runs it again at once
        await asyncio.shield(asyncio.to_thread(jobs.release, job_id))
        raise
    except Exception as exc:  # noqa: BLE001 - every failure is recorded, then retried or dead-lettered
        delay = await asyncio.to_thread(jobs.fail, job_id, exc)
        if delay is None:
            return
        raise Retry(defer=timedelta(seconds=delay)) from exc
    await asyncio.to_thread(jobs.finish, job_id)


async def sweep(ctx: dict[str, Any]) -> int:
    """Re-deliver jobs whose Redis message was lost or never sent (Redis was down at enqueue, or the worker died)."""
    try:
        ids = await asyncio.to_thread(jobs.stale_job_ids)
    except Exception:  # e.g. the worker started before migrations ran; the next minute's sweep retries
        log.warning("sweeper could not read jobs; will retry", exc_info=True)
        return 0
    for job_id in ids:
        await jobs._deliver(job_id)
    if ids:
        log.warning("sweeper redelivered jobs: %s", ids)
    return len(ids)


async def relay_outbox(ctx: dict[str, Any]) -> int:
    """Send outbox events that a crash or an outage left behind."""
    try:
        return await asyncio.to_thread(outbox.relay_due)
    except Exception:
        log.warning("outbox relay failed; will retry", exc_info=True)
        return 0


async def erasures(ctx: dict[str, Any]) -> int:
    """Accounts whose grace period ended, and records whose retention period ended."""
    await asyncio.to_thread(jobs.forget_old)
    return await asyncio.to_thread(erasure.enqueue_due)


async def abandoned_recordings(ctx: dict[str, Any]) -> int:
    """Recordings whose browser went away: use what was uploaded, and never keep audio for more than a day."""
    return await asyncio.to_thread(notetaker.sweep)


async def open_payments(ctx: dict[str, Any]) -> int:
    """Payments whose webhook did not arrive, and payment pages nobody needs any more."""
    return await asyncio.to_thread(gateway.sweep)


async def seal_audit(ctx: dict[str, Any]) -> int:
    try:
        return await asyncio.to_thread(audit.seal_new)
    except Exception:
        log.warning("audit entries were not sealed; will retry", exc_info=True)
        return 0


async def check_audit(ctx: dict[str, Any]) -> None:
    await asyncio.to_thread(audit.nightly_check)


async def plan_reminders(ctx: dict[str, Any]) -> int:
    return await asyncio.to_thread(plans.remind_ending)


async def calendars(ctx: dict[str, Any]) -> int:
    return await asyncio.to_thread(google_calendar.sync_due)


async def nightly(ctx: dict[str, Any]) -> int:
    """Fan the overnight check out into one job per therapist."""
    return await asyncio.to_thread(job_handlers.enqueue_nightly)


async def reminders(ctx: dict[str, Any]) -> None:
    await asyncio.to_thread(job_handlers.enqueue_reminders)


async def session_reminders(ctx: dict[str, Any]) -> None:
    await asyncio.to_thread(job_handlers.enqueue_session_reminders)


def _scheduled() -> list:
    """Time-based jobs run only where SCHEDULER_ENABLED is not 0 (off in development, tests and e2e)."""
    if os.getenv("SCHEDULER_ENABLED", "1") == "0":
        return []
    return [cron(nightly, hour={int(os.getenv("OVERNIGHT_HOUR_UTC", "21"))}, minute={0}, unique=True),
            cron(session_reminders, minute=set(range(0, 60, 5)), second=10, unique=True),
            cron(reminders, hour={int(os.getenv("REMINDER_HOUR_UTC", "4"))}, minute={0}, unique=True)]


class WorkerSettings:
    functions = [run_job]
    cron_jobs = [cron(sweep, second=0, run_at_startup=True, unique=True),  # once a minute
                 cron(relay_outbox, second=30, run_at_startup=True, unique=True),
                 cron(erasures, minute=15, second=0, unique=True), cron(abandoned_recordings, minute={5, 35}, second=0, unique=True),
                 cron(open_payments, minute=set(range(3, 60, 10)), second=20, unique=True),
                 cron(seal_audit, second=45, unique=True), cron(check_audit, hour={20}, minute={40}, second=0, unique=True),
                 cron(plan_reminders, hour={4}, minute={50}, second=0, unique=True),
                 cron(calendars, minute=set(range(1, 60, 5)), second=40, unique=True, timeout=280), *_scheduled()]
    redis_settings = jobs._redis_settings() if redis_url() else None
    max_tries = 1000  # retries are bounded by jobs.max_tries in Postgres, not by Arq
    job_timeout = max([jobs.JOB_TIMEOUT_SECONDS, *jobs.TIMEOUTS.values()]) + 30
    keep_result = 0  # so a finished job's id can be delivered again (requeue)
    health_check_interval = 30
    max_jobs = 10
