"""Account deletion: a grace period, then erasure, then the end of record retention."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select, text, update
from test_crypto import OneVector, _dump
from test_regressions import _book, web, world  # noqa: F401

from backend.app import erasure, rag
from backend.app.auth import create_access_token
from backend.app.db import Base, SessionLocal
from backend.app.models import (
    AccountDeletion,
    Alert,
    Booking,
    CaseMemoryChunk,
    CasePlan,
    JournalEntry,
    MoodCheckin,
    TherapistProfile,
    TherapySession,
    User,
    VerificationDocument,
)

PW = {"password": "secret1234"}


def _due(user_id: int, column: str = "erase_after") -> None:
    with SessionLocal() as db:
        db.execute(update(AccountDeletion).where(AccountDeletion.user_id == user_id).values({column: datetime.now(timezone.utc) - timedelta(minutes=1)}))
        db.commit()
    erasure.enqueue_due()


def _job(user_id: int) -> None:
    with SessionLocal() as db:
        erasure.erase(db, user_id) or erasure.purge_records(db, user_id)


def test_every_reference_to_a_user_has_a_deletion_rule() -> None:
    """A new table that points at a person cannot be added without deciding what deletion does to it."""
    found = {(t.name, c.name) for t in Base.metadata.sorted_tables for c in t.columns for fk in c.foreign_keys if fk.column.table.name == "users"}
    assert found == set(erasure.ON_ERASE)


def test_the_password_is_required_and_the_choice_can_be_undone(world) -> None:
    h = world["client"]
    assert web.post("/account/deletion", json={"password": "wrong"}, headers=h).status_code == 403
    r = web.post("/account/deletion", json=PW, headers=h)
    assert r.status_code == 200 and r.json()["requested"] is True
    assert web.post("/account/deletion", json=PW, headers=h).json()["erase_after"] == r.json()["erase_after"]  # repeating changes nothing
    _job(world["ids"]["client"])  # too early: nothing happens
    assert web.get("/auth/me", headers=h).status_code == 200
    assert web.delete("/account/deletion", headers=h).json()["requested"] is False
    assert web.get("/account/deletion", headers=h).json()["requested"] is False


def test_erasing_a_client_removes_what_is_theirs_and_keeps_the_clinical_record_until_it_expires(world, monkeypatch) -> None:
    monkeypatch.setattr(rag, "get_embedder", lambda: OneVector())
    cid, h, t = world["ids"]["client"], world["client"], world["therapist"]
    with SessionLocal() as db:
        db.get(User, cid).name = "Kavyaunique Iyer"
        db.commit()
        email = db.get(User, cid).email
    booking = _book(world).json()["id"]
    web.post("/client/journal", json={"text": "mine", "shared": True}, headers=h | {"Idempotency-Key": uuid4().hex})
    web.put("/client/mood", json={"mood": 3, "sleep_hours": 6}, headers=h)
    web.put(f"/bookings/{booking}/session-notes", json={"raw_notes": "A calm session.", "source": "typed"}, headers=t)
    web.post(f"/clients/{cid}/case-plans", json={"approach": "CBT", "formulation_text": "x", "goals": []}, headers=t)

    assert web.post("/account/deletion", json=PW, headers=h).status_code == 200
    with SessionLocal() as db:
        assert db.get(Booking, booking).status == "cancelled"  # the therapist is not left waiting
    _due(cid)
    assert web.get("/auth/me", headers=h).status_code == 401
    assert web.post("/auth/login", json={"email": email, "password": PW["password"]}).status_code == 401
    assert _dump("kavyaunique") == [] and _dump(email) == []
    with SessionLocal() as db:
        for model in (JournalEntry, MoodCheckin, CaseMemoryChunk):
            assert db.scalar(select(model).where(model.client_id == cid)) is None, model
        assert db.get(User, cid).name == "Former client"
        assert db.scalar(select(TherapySession).where(TherapySession.client_id == cid)).raw_notes == "A calm session."
    assert web.get(f"/clients/{cid}/case-plans", headers=t).status_code == 200  # the therapist can still meet their duty to keep records

    _due(cid, "records_until")
    _job(cid)
    with SessionLocal() as db:
        assert db.get(User, cid) is None
        for model in (TherapySession, CasePlan, Booking, Alert):
            assert db.scalar(select(model).where(model.client_id == cid)) is None, model


def test_no_retention_deletes_everything_at_once(world, monkeypatch) -> None:
    monkeypatch.setenv("CLINICAL_RETENTION_DAYS", "0")
    cid = world["ids"]["client"]
    _book(world)
    web.post("/account/deletion", json=PW, headers=world["client"])
    _due(cid)
    with SessionLocal() as db:
        assert db.get(User, cid) is None


def test_people_who_are_relied_on_must_hand_over_first(world, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    booking = _book(world).json()["id"]
    assert "upcoming sessions" in web.post("/account/deletion", json=PW, headers=world["therapist"]).json()["detail"]
    assert "therapists" in web.post("/account/deletion", json=PW, headers=world["owner"]).json()["detail"]
    web.post(f"/bookings/{booking}/cancel", headers=world["therapist"])
    folder = tmp_path / "verification"
    folder.mkdir()
    stored = folder / uuid4().hex
    stored.write_bytes(b"degree")
    with SessionLocal() as db:
        db.add(VerificationDocument(owner_type="therapist", owner_id=world["profile"], doc_type="degree", filename="d.pdf",
                                    content_type="application/pdf", size=6, storage_key=stored.name))
        db.commit()
    assert web.post("/account/deletion", json=PW, headers=world["therapist"]).status_code == 200
    _due(world["ids"]["therapist"])
    assert not stored.exists()
    assert web.get(f"/therapists/{world['profile']}").status_code == 404
    with SessionLocal() as db:
        p = db.get(TherapistProfile, world["profile"])
        assert p.verified is False and p.bio == "" and p.left_practice_at is not None
    assert web.post("/account/deletion", json=PW, headers=world["owner"]).status_code == 200
    _due(world["ids"]["owner"])
    with SessionLocal() as db:
        assert db.scalar(text("SELECT status FROM practices WHERE id = :i"), {"i": world["practice"]}) == "draft"


@pytest.mark.parametrize("role", ["admin"])
def test_admins_cannot_delete_themselves(role) -> None:
    from test_regressions import _user

    assert web.post("/account/deletion", json=PW, headers=_user(role)[1]).status_code == 409


def test_nobody_can_ask_for_someone_elses_account() -> None:
    assert web.post("/account/deletion", json=PW).status_code == 401
    assert web.get("/account/deletion", headers={"Authorization": f"Bearer {create_access_token('no@example.com', 'client')}"}).status_code == 401
