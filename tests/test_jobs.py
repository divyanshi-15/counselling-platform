import asyncio
import os
from datetime import timedelta
from uuid import uuid4

import pytest
from arq.worker import Worker
from sqlalchemy import delete, update

from backend.app import jobs
from backend.app.db import SessionLocal
from backend.app.models import Job
from backend.app.worker import run_job

needs_redis = pytest.mark.skipif(not os.getenv("REDIS_URL"), reason="REDIS_URL not configured (compose and CI set it)")


@pytest.fixture(autouse=True)
def queue(monkeypatch):
    """A private queue so a real worker on the same Redis never sees test jobs."""
    monkeypatch.delenv("JOBS_INLINE", raising=False)  # these tests exercise the real queue
    monkeypatch.setenv("JOBS_QUEUE", f"arq:test:{uuid4().hex}")
    monkeypatch.setenv("JOBS_BACKOFF_BASE_SECONDS", "0")
    yield
    with SessionLocal() as db:
        db.execute(delete(Job).where(Job.kind.like("test.%")))
        db.commit()


def drain() -> None:
    """Run a worker until the queue is empty. On a busy machine burst mode can stop while a retry is still queued, so look
    again; a job that was lost is not in the queue, and its test still fails."""
    async def go():
        left = 1
        for _ in range(20):
            w = Worker(functions=[run_job], cron_jobs=[], redis_settings=jobs._redis_settings(), queue_name=os.environ["JOBS_QUEUE"],
                       burst=True, handle_signals=False, keep_result=0, max_tries=1000, poll_delay=0.05)
            await w.main()
            left = await w.pool.zcard(os.environ["JOBS_QUEUE"])
            await w.close()
            if not left:
                return
        raise AssertionError(f"{left} jobs never left the queue")
    asyncio.run(go())


def get(job_id: int) -> Job:
    with SessionLocal() as db:
        return db.get(Job, job_id)


def test_payload_must_be_identifiers_only(monkeypatch) -> None:
    monkeypatch.setitem(jobs.HANDLERS, "test.noop", lambda p: None)
    for bad in ({"note": "x" * 65}, {"obj": object()}, {"a": {"b": {"c": {"d": {"e": 1}}}}}, {1: "int key"}):
        with pytest.raises(ValueError):
            jobs.enqueue("test.noop", bad)
    with pytest.raises(ValueError):
        jobs.enqueue("test.unknown")


@needs_redis
def test_job_runs_and_records_success(monkeypatch) -> None:
    seen = []
    monkeypatch.setitem(jobs.HANDLERS, "test.ok", lambda p: seen.append(p))
    job = jobs.enqueue("test.ok", {"client_id": 7}, practice_id=3, user_id=9)
    assert get(job.id).status == "queued"
    drain()
    done = get(job.id)
    assert done.status == "succeeded" and done.attempts == 1 and done.finished_at and done.last_error is None
    assert seen == [{"client_id": 7}]


@needs_redis
def test_failures_retry_with_backoff_then_succeed(monkeypatch) -> None:
    calls = []

    def flaky(payload):
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("temporary")

    monkeypatch.setitem(jobs.HANDLERS, "test.flaky", flaky)
    job = jobs.enqueue("test.flaky", max_tries=5)
    drain()
    done = get(job.id)
    assert done.status == "succeeded" and done.attempts == 3 and len(calls) == 3


@needs_redis
def test_exhausted_job_is_dead_lettered_with_a_redacted_error(monkeypatch) -> None:
    def always(payload):
        raise ValueError("could not use 'secret client words'")

    monkeypatch.setitem(jobs.HANDLERS, "test.dead", always)
    job = jobs.enqueue("test.dead", max_tries=3)
    drain()
    dead = get(job.id)
    assert dead.status == "dead" and dead.attempts == 3 and dead.dead_at is not None
    assert "ValueError" in dead.last_error and "secret client words" not in dead.last_error


@needs_redis
def test_delivering_twice_runs_the_handler_once(monkeypatch) -> None:
    runs = []
    monkeypatch.setitem(jobs.HANDLERS, "test.once", lambda p: runs.append(1))
    job = jobs.enqueue("test.once")
    asyncio.run(run_job({}, job.id))
    asyncio.run(run_job({}, job.id))  # a redelivered message for a finished job
    assert runs == [1] and get(job.id).status == "succeeded"


def test_idempotency_key_returns_the_same_job(monkeypatch) -> None:
    monkeypatch.setitem(jobs.HANDLERS, "test.noop", lambda p: None)
    monkeypatch.setenv("REDIS_URL", "")
    a = jobs.enqueue("test.noop", idempotency_key=f"k-{uuid4().hex}")
    b = jobs.enqueue("test.noop", idempotency_key=a.idempotency_key)
    assert a.id == b.id


def test_enqueue_survives_a_redis_outage_and_the_sweeper_redelivers(monkeypatch) -> None:
    monkeypatch.setitem(jobs.HANDLERS, "test.later", lambda p: None)
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")  # nothing listens here
    job = jobs.enqueue("test.later")  # must not raise
    assert get(job.id).status == "queued"
    assert job.id not in jobs.stale_job_ids()  # too fresh to sweep
    with SessionLocal() as db:
        db.execute(update(Job).where(Job.id == job.id).values(updated_at=jobs._now() - timedelta(minutes=5)))
        db.commit()
    assert job.id in jobs.stale_job_ids()


def test_orphaned_running_job_is_put_back_in_the_queue(monkeypatch) -> None:
    monkeypatch.setitem(jobs.HANDLERS, "test.orphan", lambda p: None)
    monkeypatch.setenv("REDIS_URL", "")
    job = jobs.enqueue("test.orphan")
    with SessionLocal() as db:  # a worker died mid-job
        db.execute(update(Job).where(Job.id == job.id).values(status="running", updated_at=jobs._now() - timedelta(hours=1)))
        db.commit()
    assert job.id in jobs.stale_job_ids()
    assert get(job.id).status == "queued"


def test_backoff_grows_and_is_capped(monkeypatch) -> None:
    monkeypatch.setenv("JOBS_BACKOFF_BASE_SECONDS", "10")
    d = [jobs.backoff_seconds(n) for n in (1, 2, 3, 4, 20)]
    assert 8 <= d[0] <= 12 and 16 <= d[1] <= 24 and 32 <= d[2] <= 48 and 64 <= d[3] <= 96
    assert d[4] <= 900 * 1.2
