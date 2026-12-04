from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from backend.app import jobs
from backend.app.auth import create_access_token, hash_password
from backend.app.db import SessionLocal
from backend.app.main import app
from backend.app.models import AuditLog, Job, User

client = TestClient(app)


@pytest.fixture
def people(monkeypatch):
    monkeypatch.delenv("JOBS_INLINE", raising=False)
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setitem(jobs.HANDLERS, "test.api", lambda p: None)
    with SessionLocal() as db:
        users = {}
        for name, role in (("admin", "admin"), ("a", "therapist"), ("b", "therapist"), ("owner", "practice_owner"), ("client", "client")):
            u = User(email=f"{name}-{uuid4().hex[:8]}@example.com", password_hash=hash_password("x" * 12), role=role)
            db.add(u)
            users[name] = u
        db.commit()
        out = {n: ({"Authorization": "Bearer " + create_access_token(u.email, u.role)}, u.id) for n, u in users.items()}
    yield out
    with SessionLocal() as db:
        db.execute(delete(Job).where(Job.kind == "test.api"))
        db.execute(delete(AuditLog).where(AuditLog.action == "job.requeue", AuditLog.actor_id.in_([i for _, i in out.values()])))
        db.execute(delete(User).where(User.id.in_([i for _, i in out.values()])))
        db.commit()


def make(people, who="a", **kw):
    return jobs.enqueue("test.api", user_id=people[who][1], **kw)


def test_creator_and_admin_can_read_others_get_404(people) -> None:
    job = make(people)
    h = lambda n: people[n][0]  # noqa: E731
    ok = client.get(f"/jobs/{job.id}", headers=h("a"))
    assert ok.status_code == 200 and ok.json()["status"] == "queued" and "payload" not in ok.json()
    assert client.get(f"/jobs/{job.id}", headers=h("admin")).status_code == 200
    for other in ("b", "owner", "client"):
        assert client.get(f"/jobs/{job.id}", headers=h(other)).status_code == 404  # cross-user and cross-role: not visible
    assert client.get(f"/jobs/{job.id}").status_code == 401
    assert client.get("/jobs/99999999", headers=h("a")).status_code == 404  # same answer as someone else's job


def test_admin_lists_dead_jobs_and_requeues_with_audit(people) -> None:
    job = make(people)
    with SessionLocal() as db:
        j = db.get(Job, job.id)
        j.status, j.attempts = "dead", j.max_tries
        db.commit()
    admin = people["admin"][0]
    listed = client.get("/admin/jobs", headers=admin).json()
    assert job.id in [j["id"] for j in listed]
    for who in ("a", "owner", "client"):
        assert client.get("/admin/jobs", headers=people[who][0]).status_code == 403
        assert client.post(f"/admin/jobs/{job.id}/requeue", headers=people[who][0]).status_code == 403
    r = client.post(f"/admin/jobs/{job.id}/requeue", headers=admin)
    assert r.status_code == 200 and r.json()["status"] == "queued" and r.json()["attempts"] == 0
    with SessionLocal() as db:
        assert db.scalars(select(AuditLog).where(AuditLog.action == "job.requeue", AuditLog.entity_id == job.id)).first() is not None
    assert client.post(f"/admin/jobs/{job.id}/requeue", headers=admin).status_code == 409  # not dead any more
    assert client.post("/admin/jobs/99999999/requeue", headers=admin).status_code == 404
