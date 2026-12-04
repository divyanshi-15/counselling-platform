import asyncio
import os
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from arq.worker import Worker
from sqlalchemy import delete, func, select, update

from backend.app import job_handlers, jobs
from backend.app.agents import launch
from backend.app.db import SessionLocal
from backend.app.models import AgentRun, CaseMemoryChunk, Job, PendingAction, Practice, TherapistProfile, TherapySession, User
from backend.app.worker import run_job
from backend.scripts import seed as seed_mod

needs_redis = pytest.mark.skipif(not os.getenv("REDIS_URL"), reason="REDIS_URL not configured (compose and CI set it)")


@pytest.fixture
def seeded():
    def wipe():
        with SessionLocal() as db:
            db.execute(delete(Job).where(Job.kind.in_(("monitor.therapist", "reminders.run", "launch.run", "rag.index_session"))))
            db.execute(delete(User).where(User.email.in_([row[0] for row in seed_mod.LOGINS])))
            db.execute(delete(Practice).where(Practice.slug.in_(seed_mod.PRACTICE_SLUGS)))
            db.commit()
    wipe()
    with SessionLocal() as db:
        seed_mod.seed(db, load_kb=False)
    yield
    wipe()


@pytest.fixture
def real_queue(monkeypatch):
    monkeypatch.delenv("JOBS_INLINE", raising=False)
    monkeypatch.setenv("JOBS_QUEUE", f"arq:test:{uuid4().hex}")
    monkeypatch.setenv("JOBS_BACKOFF_BASE_SECONDS", "0")


def drain(n_workers: int = 1) -> None:
    async def go():
        workers = [Worker(functions=[run_job], cron_jobs=[], redis_settings=jobs._redis_settings(), queue_name=os.environ["JOBS_QUEUE"],
                          burst=True, handle_signals=False, keep_result=0, max_tries=1000, poll_delay=0.05) for _ in range(n_workers)]
        await asyncio.gather(*(w.main() for w in workers))
        for w in workers:
            await w.close()
    asyncio.run(go())


def test_nightly_fan_out_is_one_job_per_therapist_per_day(seeded, real_queue, monkeypatch) -> None:
    monkeypatch.setenv("REDIS_URL", "")  # record the jobs without delivering them
    with SessionLocal() as db:
        therapists = db.scalar(select(func.count()).select_from(TherapistProfile))
    day = "2031-01-01"
    assert job_handlers.enqueue_nightly(day) == therapists
    job_handlers.enqueue_nightly(day)  # a second worker, or a restart, firing the same cron
    with SessionLocal() as db:
        keys = db.scalars(select(Job.idempotency_key).where(Job.kind == "monitor.therapist", Job.idempotency_key.like(f"%:{day}"))).all()
    assert len(keys) == therapists == len(set(keys))
    job_handlers.enqueue_reminders(day)
    job_handlers.enqueue_reminders(day)
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Job).where(Job.idempotency_key == f"reminders:{day}")) == 1


@needs_redis
def test_two_workers_run_a_job_once(real_queue, monkeypatch) -> None:
    runs = []
    monkeypatch.setitem(jobs.HANDLERS, "test.shared", lambda p: runs.append(1))
    job = jobs.enqueue("test.shared")
    drain(n_workers=2)
    assert runs == [1]
    with SessionLocal() as db:
        assert db.get(Job, job.id).status == "succeeded"
        db.execute(delete(Job).where(Job.kind == "test.shared"))
        db.commit()


@needs_redis
def test_a_killed_launch_run_resumes_without_duplicate_steps(seeded, real_queue, monkeypatch) -> None:
    real_redis = os.environ["REDIS_URL"]
    monkeypatch.setenv("REDIS_URL", "")  # the original delivery never happened (or the worker died holding the job)
    with SessionLocal() as db:
        practice = db.scalar(select(Practice).where(Practice.slug == "calm-minds-bengaluru"))
        pid, owner_id = practice.id, practice.owner_id
        run_id = uuid4().hex
        db.add_all([
            AgentRun(practice_id=pid, run_id=run_id, step=0, tool="run_request", summary="Calm CBT practice for young professionals.", agent="launch_idea"),
            AgentRun(practice_id=pid, run_id=run_id, step=1, tool="draft_plan", summary="partial work from the crashed run", agent="launch_idea"),
        ])
        db.commit()
    job = jobs.enqueue("launch.run", {"run_id": run_id, "practice_id": pid, "user_id": owner_id}, practice_id=pid, user_id=owner_id)
    with SessionLocal() as db:  # the worker claimed it and died
        db.execute(update(Job).where(Job.id == job.id).values(status="running", updated_at=jobs._now() - timedelta(hours=1)))
        db.commit()
    assert job.id in jobs.stale_job_ids()  # the sweeper notices and puts it back
    monkeypatch.setenv("REDIS_URL", real_redis)
    jobs.deliver(job.id)
    plan = {"status": "complete", "plan": {"page": {}}, "trace": [], "tokens_in": 1, "tokens_out": 1, "cost_usd": None, "message": None}
    with patch.object(launch, "run_idea_launch", return_value=plan) as agent:
        drain()
    assert agent.call_count == 1
    with SessionLocal() as db:
        assert db.get(Job, job.id).status == "succeeded"
        tools = [r.tool for r in db.scalars(select(AgentRun).where(AgentRun.run_id == run_id).order_by(AgentRun.step))]
        assert tools == ["run_request", "run_complete"]  # the crashed run's partial step is gone, nothing doubled
        assert len(db.scalars(select(PendingAction).where(PendingAction.type == "launch_plan", PendingAction.payload["run_id"].as_string() == run_id)).all()) == 1


def test_a_finished_launch_run_is_not_run_again(seeded, monkeypatch) -> None:
    from backend.app import launch_flow

    with SessionLocal() as db:
        practice = db.scalar(select(Practice).where(Practice.slug == "calm-minds-bengaluru"))
        pid, run_id = practice.id, uuid4().hex
        db.add_all([AgentRun(practice_id=pid, run_id=run_id, step=0, tool="run_request", summary="An idea long enough.", agent="launch_idea"),
                    AgentRun(practice_id=pid, run_id=run_id, step=99, tool="run_complete", summary="done", agent="launch_idea")])
        db.commit()
    with patch.object(launch, "run_idea_launch") as agent:
        launch_flow.execute_run(run_id, pid, 1)  # redelivered
    agent.assert_not_called()


def test_saving_notes_does_not_wait_for_embedding(seeded, real_queue, monkeypatch) -> None:
    """The PUT returns once the notes are saved; the embedding is a queued job that reads the notes back and indexes them."""
    from fastapi.testclient import TestClient

    from backend.app.auth import create_access_token
    from backend.app.main import app
    from backend.app.models import Booking

    monkeypatch.setenv("REDIS_URL", "")  # queued, not delivered
    with SessionLocal() as db:
        therapist = db.scalar(select(User).where(User.email == "therapist@example.com"))
        alpha = db.scalar(select(User.id).where(User.email == "client@example.com"))
        booking = db.scalars(select(Booking).where(Booking.client_id == alpha).order_by(Booking.id)).first()
        headers = {"Authorization": f"Bearer {create_access_token(therapist.email, therapist.role)}"}
    note = f"Client sleeps badly before exams {uuid4().hex}."
    r = TestClient(app).put(f"/bookings/{booking.id}/session-notes", headers=headers, json={"raw_notes": note, "source": "typed"})
    assert r.status_code == 200
    with SessionLocal() as db:
        session = db.scalar(select(TherapySession).where(TherapySession.booking_id == booking.id))
        job = db.scalar(select(Job).where(Job.kind == "rag.index_session", Job.payload["session_id"].as_integer() == session.id).order_by(Job.id.desc()))
        assert job is not None and job.status == "queued" and note not in str(job.payload)  # ids only
        before = db.scalar(select(func.count()).select_from(CaseMemoryChunk).where(CaseMemoryChunk.source_id == session.id, CaseMemoryChunk.text.contains(note[:30])))
    assert before == 0
    jobs.run_inline(job.id)
    with SessionLocal() as db:
        assert db.get(Job, job.id).status == "succeeded"
        assert db.scalar(select(func.count()).select_from(CaseMemoryChunk).where(CaseMemoryChunk.source_id == session.id, CaseMemoryChunk.text.contains(note[:30]))) >= 1
