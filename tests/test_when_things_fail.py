"""A full disk, a database that refuses writes, a queue that hangs, a worker that is stopped: what people still get."""
from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, select, update
from sqlalchemy.exc import OperationalError
from starlette.testclient import TestClient
from test_care_tools import pair  # noqa: F401
from test_regressions import _alerts, web, world  # noqa: F401

from backend.app import jobs, messages, security, verification, worker
from backend.app.db import SessionLocal, engine
from backend.app.models import Job, User
from backend.scripts import check_data, reencrypt
from backend.scripts.create_admin import create_admin, reset_admin

CRISIS = "I want to end my life tonight"


@pytest.fixture
def read_only():
    """Every INSERT fails, the way it does when the database disk is full."""
    def refuse(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("INSERT"):
            raise OperationalError(statement, {}, Exception("could not extend file: No space left on device"))
    event.listen(engine, "before_cursor_execute", refuse)
    yield
    event.remove(engine, "before_cursor_execute", refuse)


def test_a_crisis_is_answered_when_nothing_can_be_saved(pair, read_only) -> None:  # noqa: F811
    asks = [("post", "/client/journal", {"text": CRISIS, "shared": True}), ("put", "/client/mood", {"mood": 1, "sleep_hours": 3, "note": CRISIS}),
            ("post", f"/messages/{pair['tid']}", {"text": CRISIS, "key": "disk-full-1"})]
    for method, path, body in asks:
        out = web.request(method, path, json=body, headers=pair["client"] | {"Idempotency-Key": "disk-full-1"})
        assert out.status_code == 200 and out.json()["status"] == "crisis" and "14416" in out.json()["message"], (path, out.text)


def test_a_full_file_disk_loses_the_file_not_the_alert(pair, monkeypatch) -> None:  # noqa: F811
    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(messages.Path, "write_bytes", full)
    out = web.post(f"/messages/{pair['tid']}/file", data={"text": CRISIS, "key": "file-disk-1"}, files={"file": ("note.pdf", b"%PDF-1.4 sample", "application/pdf")}, headers=pair["client"])
    assert "14416" in out.text and _alerts(pair["cid"]) == 1


def test_health_is_not_ok_without_a_database(monkeypatch) -> None:
    assert web.get("/health").status_code == 200
    monkeypatch.setattr("backend.app.main.engine", None)
    out = web.get("/health")
    assert out.status_code == 503 and out.json()["db"] == "unavailable"


def test_a_queue_that_hangs_does_not_hold_up_the_page(monkeypatch) -> None:
    async def hangs(*a, **k):
        await asyncio.sleep(60)
    monkeypatch.setattr(jobs, "redis_url", lambda: "redis://127.0.0.1:1/0")
    monkeypatch.setattr(jobs, "create_pool", hangs)
    started = time.perf_counter()
    assert jobs.deliver(1) is False and time.perf_counter() - started < 3


def _job(**values) -> int:
    with SessionLocal() as db:
        job = Job(kind="test.slow", payload={}, max_tries=3)
        db.add(job)
        db.commit()
        if values:
            db.execute(update(Job).where(Job.id == job.id).values(**values))
            db.commit()
        return job.id


def _status(job_id: int) -> str | None:
    with SessionLocal() as db:
        return db.scalar(select(Job.status).where(Job.id == job_id))


def test_a_stopped_worker_puts_its_job_back(monkeypatch) -> None:
    monkeypatch.setitem(jobs.HANDLERS, "test.slow", lambda payload: time.sleep(0.5))
    job_id = _job()

    async def stop_midway() -> None:
        task = asyncio.create_task(worker.run_job({}, job_id))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(stop_midway())
    assert _status(job_id) == "queued"


def test_a_job_that_keeps_killing_the_worker_is_given_up_and_old_ones_are_forgotten() -> None:
    long_ago = datetime.now(timezone.utc) - timedelta(days=40)
    killer, unlucky, old = _job(status="running", attempts=3, updated_at=long_ago), _job(status="running", attempts=1, updated_at=long_ago), _job(status="succeeded", finished_at=long_ago)
    ids = jobs.stale_job_ids()
    assert killer not in ids and _status(killer) == "dead" and unlucky in ids
    jobs.forget_old()
    assert _status(old) is None and _status(killer) == "dead"


def test_licence_files_are_sealed_and_older_ones_still_open(world, monkeypatch, tmp_path) -> None:  # noqa: F811
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    data = b"%PDF-1.4 a licence"
    with SessionLocal() as db:
        doc = verification.store_file(db, verification.OWNER_TYPE, world["profile"], "degree", "degree.pdf", data)
        db.commit()
        doc_id, key = doc.id, doc.storage_key
    path = verification.upload_dir() / key
    assert b"licence" not in path.read_bytes()
    read = lambda: web.get(f"/verification-documents/{doc_id}/download", headers=world["therapist"])  # noqa: E731
    assert read().content == data
    path.write_bytes(data)  # as it was stored before
    assert read().content == data
    assert reencrypt.files() >= 1 and b"licence" not in path.read_bytes() and read().content == data
    assert reencrypt.files() == 0


def test_the_data_check_notices_the_wrong_key(pair, monkeypatch) -> None:  # noqa: F811
    web.post("/client/journal", json={"text": "An ordinary day", "shared": True}, headers=pair["client"] | {"Idempotency-Key": "key-check"})
    with SessionLocal() as db:
        users, opened = check_data.check(db)
        assert users and opened
    monkeypatch.setenv("CLINICAL_KEYS", "other:" + "QUFB" * 10 + "QUE=")
    with SessionLocal() as db, pytest.raises(Exception):  # noqa: B017
        check_data.check(db)


def test_production_refuses_example_passwords(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setattr(security, "settings", replace(security.settings, jwt_secret="a-long-private-value"))
    for name, example in (("POSTGRES_PASSWORD", "postgres"), ("APP_DB_PASSWORD", "app_user")):
        monkeypatch.setenv("POSTGRES_PASSWORD", "private")
        monkeypatch.setenv("APP_DB_PASSWORD", "private")
        security.assert_safe_secrets()
        monkeypatch.setenv(name, example)
        with pytest.raises(security.UnsafeConfigError, match=name):
            security.assert_safe_secrets()


def test_an_admin_can_get_a_new_password_from_the_server() -> None:
    email = f"boss-{time.time_ns()}@example.com"
    with SessionLocal() as db:
        create_admin(db, email, "Str0ng$ecretx")
        reset_admin(db, email, "An0ther$ecret")
        with pytest.raises(ValueError):
            reset_admin(db, "client@example.com", "An0ther$ecret")
    own = TestClient(web.app)  # a sign-in leaves a cookie, so not in the shared one
    assert own.post("/auth/login", json={"email": email, "password": "Str0ng$ecretx"}).status_code == 401
    assert own.post("/auth/login", json={"email": email, "password": "An0ther$ecret"}).status_code == 200
    with SessionLocal() as db:
        db.delete(db.scalars(select(User).where(User.email == email)).one())
        db.commit()
