"""Arq worker: `arq backend.app.worker.WorkerSettings`. One Arq function runs every registered job kind, so retry,
backoff, status and dead-lettering live in one place (backend/app/jobs.py).

Handlers are synchronous (our SQLAlchemy code is), so each runs in a thread and the event loop stays free."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from arq import Retry, cron

from backend.app import jobs, outbox
from backend.app.redis_client import redis_url

log = logging.getLogger(__name__)


async def run_job(ctx: dict[str, Any], job_id: int) -> None:
    job = await asyncio.to_thread(jobs.claim, job_id)
    if job is None:  # finished, dead, unknown or already running: delivering twice is harmless
        return
    handler = jobs.HANDLERS.get(job.kind)
    try:
        if handler is None:
            raise LookupError(f"no handler registered for job kind '{job.kind}'")
        await asyncio.wait_for(asyncio.to_thread(handler, dict(job.payload)), timeout=jobs.JOB_TIMEOUT_SECONDS)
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


class WorkerSettings:
    functions = [run_job]
    cron_jobs = [cron(sweep, second=0, run_at_startup=True, unique=True),  # once a minute
                 cron(relay_outbox, second=30, run_at_startup=True, unique=True)]
    redis_settings = jobs._redis_settings() if redis_url() else None
    max_tries = 1000  # retries are bounded by jobs.max_tries in Postgres, not by Arq
    job_timeout = jobs.JOB_TIMEOUT_SECONDS + 30
    keep_result = 0  # so a finished job's id can be delivered again (requeue)
    health_check_interval = 30
    max_jobs = 10
