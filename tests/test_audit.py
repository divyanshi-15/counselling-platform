"""The audit log cannot be changed quietly."""
from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_regressions import _user, web, world  # noqa: F401

from backend.app import audit
from backend.app.db import SessionLocal
from backend.app.models import AuditLog, Notification


@pytest.fixture
def admin():
    return _user("admin")


@pytest.fixture
def chain(admin):
    """Ten sealed entries, on a clean chain."""
    with SessionLocal() as db:
        db.add_all([AuditLog(action="test.sealed", actor_id=admin[0], entity_type="user", entity_id=n, details={"n": n, "b": "ह"}) for n in range(10)])
        db.commit()
    while audit.seal_new():
        pass
    with SessionLocal() as db:
        assert audit.check(db).ok
        return [r.id for r in db.query(AuditLog).filter(AuditLog.actor_id == admin[0]).order_by(AuditLog.id)]


def _owner(*statements: str) -> None:
    """Somebody with full rights to the database, who also switches the triggers off. Undone by the caller."""
    engine = create_engine(os.environ.get("OWNER_DATABASE_URL") or os.environ["DATABASE_URL"])
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        for s in statements:
            conn.execute(text(s))
    engine.dispose()


def _check(admin, checkpoint=None):
    r = web.post("/admin/activity/check", json={"checkpoint": checkpoint}, headers=admin[1])
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("statement", ["UPDATE audit_log SET action = 'x' WHERE id = {i}", "DELETE FROM audit_log WHERE id = {i}", "DELETE FROM audit_seals WHERE audit_id = {i}", "TRUNCATE audit_log"])
def test_the_database_refuses_to_change_an_entry(chain, statement) -> None:
    with SessionLocal() as db, pytest.raises(DBAPIError):
        db.execute(text(statement.format(i=chain[0])))


@pytest.mark.parametrize("change,back,says", [
    ("UPDATE audit_log SET actor_id = actor_id + 1 WHERE id = {i}", "UPDATE audit_log SET actor_id = actor_id - 1 WHERE id = {i}", "not what was sealed"),
    ("UPDATE audit_log SET details = '{{}}' WHERE id = {i}", """UPDATE audit_log SET details = '{{"n": 4, "b": "ह"}}' WHERE id = {i}""", "not what was sealed"),
    ("UPDATE audit_log SET id = -1 WHERE id = {i}", "UPDATE audit_log SET id = {i} WHERE id = -1", "was removed"),
    ("UPDATE audit_seals SET number = -1 WHERE audit_id = {i}", "UPDATE audit_seals SET number = (SELECT max(b.number) + 1 FROM audit_seals b WHERE b.audit_id < {i}) WHERE audit_id = {i}", "is missing"),
])
def test_a_change_made_behind_its_back_is_found(admin, chain, change, back, says) -> None:
    _owner(change.format(i=chain[4]).replace("{{", "{").replace("}}", "}"))
    try:
        found = _check(admin)
        assert not found["ok"] and found["checkpoint"] is None
        assert says in found["problem"] or says == "is missing" and "Seal" in found["problem"]
        assert audit.nightly_check() is False
        with SessionLocal() as db:
            assert db.query(Notification).filter_by(user_id=admin[0], kind="audit_problem").count() == 1
    finally:
        _owner(back.format(i=chain[4]).replace("{{", "{").replace("}}", "}"))
    assert _check(admin)["ok"]


def test_cutting_off_the_end_is_found_with_a_checkpoint(admin, chain) -> None:
    kept = _check(admin)["checkpoint"]
    assert _check(admin, kept)["ok"]
    _owner(f"DELETE FROM audit_seals WHERE audit_id = {chain[-1]}", f"DELETE FROM audit_log WHERE id = {chain[-1]}")
    assert _check(admin)["ok"]  # nothing in the database gives it away
    assert "checkpoint" in _check(admin, kept)["problem"]


def test_admins_see_who_did_what_but_never_a_clients_name(admin, world) -> None:
    with SessionLocal() as db:
        db.add_all([AuditLog(action="test.view", actor_id=world["ids"][w], entity_type="booking", entity_id=1, details={}) for w in ("client", "therapist")])
        db.commit()
    items = web.get("/admin/activity?about=test.view", headers=admin[1]).json()["items"][:2]
    assert [i["who"] for i in items] == ["Therapist", "A client"]
    for who in ("client", "therapist", "owner"):
        assert web.get("/admin/activity", headers=world[who]).status_code == 403
