"""Clinical text is encrypted before it reaches Postgres, stays searchable, and survives a key change."""
from __future__ import annotations

import base64
import os
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from test_regressions import _book, web, world  # noqa: F401

from backend.app import crypto, rag
from backend.app.db import Base, SessionLocal
from backend.app.models import CaseMemoryChunk, JournalEntry, PendingAction, User
from backend.scripts import reencrypt


class OneVector:
    """Every text looks alike, so only the word search can tell notes apart."""
    def embed_passages(self, texts):
        return [[1.0] + [0.0] * 383 for _ in texts]

    def embed_query(self, _):
        return [1.0] + [0.0] * 383


def _key(name: str) -> str:
    return f"{name}:{base64.b64encode(os.urandom(32)).decode()}"


def test_round_trip_and_tamper_detection() -> None:
    a, b = crypto.encrypt("नींद नहीं आती", "sessions.raw_notes"), crypto.encrypt("नींद नहीं आती", "sessions.raw_notes")
    assert a != b and crypto.decrypt(a, "sessions.raw_notes") == "नींद नहीं आती"
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(a, "journal_entries.text")  # moved to another column
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(a[:-6] + ("AAAAAA" if a[-6:] != "AAAAAA" else "BBBBBB"), "sessions.raw_notes")
    assert crypto.decrypt("written before encryption", "sessions.raw_notes") == "written before encryption"


@pytest.mark.parametrize("bad", ["k1:short", "k1:" + base64.b64encode(b"x" * 16).decode(), "dev:" + base64.b64encode(b"x" * 32).decode(), "nokey"])
def test_bad_keys_are_refused(monkeypatch, bad) -> None:
    monkeypatch.setenv("CLINICAL_KEYS", bad)
    with pytest.raises(crypto.KeyConfigError):
        crypto.encrypt("x", "a.b")


def test_production_needs_a_real_key(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("CLINICAL_KEYS", "")
    with pytest.raises(crypto.KeyConfigError):
        crypto.assert_keys_configured()


def _dump(marker: str, *, digits: bool = False) -> list[str]:
    """Every table and column whose stored value contains the marker, read past the ORM.
    A short run of digits also occurs by chance in timestamps and hashes: digits=True finds it only standing by itself."""
    test, value = ("~", f"(^|[^0-9a-zA-Z.]){marker}([^0-9a-zA-Z]|$)") if digits else ("ILIKE", f"%{marker}%")
    hits = []
    with SessionLocal() as db:
        for table in Base.metadata.sorted_tables:
            if db.scalar(text(f"SELECT count(*) FROM {table.name} t WHERE row_to_json(t)::text {test} :m"), {"m": value}):
                hits.append(table.name)
    return hits


def test_nothing_a_client_or_therapist_writes_is_stored_in_plain_text(world, monkeypatch) -> None:
    monkeypatch.setattr(rag, "get_embedder", lambda: OneVector())
    word = "zebra" + uuid4().hex[:10]
    key = lambda: {"Idempotency-Key": uuid4().hex}  # noqa: E731
    booking = _book(world).json()["id"]
    cid = world["ids"]["client"]
    ok = [
        web.post(f"/bookings/{booking}/intake-response", json={"answers": {"goals": f"I want {word}", "history": "none"}}, headers=world["client"]),
        web.post("/client/journal", json={"text": f"Today {word}", "shared": True}, headers=world["client"] | key()),
        web.put("/client/mood", json={"mood": 3, "sleep_hours": 6, "note": f"about {word}"}, headers=world["client"]),
        web.put(f"/bookings/{booking}/session-notes", json={"raw_notes": f"Talked about {word} and sleep.", "source": "typed"}, headers=world["therapist"]),
        web.post(f"/clients/{cid}/case-plans", json={"approach": "CBT", "formulation_text": f"Formulation {word}", "goals": [{"id": "g1", "text": f"Goal {word}"}]}, headers=world["therapist"]),
        web.post("/practices/contact", json={"name": "A", "email": "a@example.com", "practice": "P", "message": f"Question {word}", "slug": _slug(world)}, headers=key()),
    ]
    assert [r.status_code for r in ok] == [200] * len(ok), [r.text for r in ok if r.status_code != 200]
    assert _dump(word) == []
    # and everyone allowed to read it still can
    assert word in web.get(f"/bookings/{booking}/session-notes", headers=world["therapist"]).text
    assert word in web.get(f"/clients/{cid}/journal", headers=world["therapist"]).text
    assert word in web.get("/client/export", headers=world["client"]).text


def _slug(world) -> str:
    from backend.app.models import Practice

    with SessionLocal() as db:
        return db.get(Practice, world["practice"]).slug


def test_word_search_works_on_encrypted_notes_and_stays_with_one_client(world, monkeypatch) -> None:
    monkeypatch.setattr(rag, "get_embedder", lambda: OneVector())
    _book(world), _book(world, "other", 1)
    with SessionLocal() as db:
        therapist = db.get(User, world["ids"]["therapist"])
        for text_ in ("Walks by the river each morning.", "Worried about sleeping before exams.", "Cooks with a neighbour."):
            rag.add_case_memory(db, therapist, world["ids"]["client"], text_, "session_note")
        rag.add_case_memory(db, therapist, world["ids"]["other"], "Worried about sleeping before exams.", "session_note")
        found = rag.retrieve_case_memory(db, therapist, world["ids"]["client"], "exam worry and sleep", k=3)  # stems match, not exact words
        assert found[0].text == "Worried about sleeping before exams."
        a, b = (db.scalar(select(CaseMemoryChunk.tsv).where(CaseMemoryChunk.client_id == world["ids"][w], CaseMemoryChunk.id.is_not(None)).order_by(
            CaseMemoryChunk.id.desc())) for w in ("client", "other"))
        assert "sleep" not in b and not set(a.split()) & set(b.split())


def test_queries_can_still_find_actions_by_client(world) -> None:
    with SessionLocal() as db:
        db.add(PendingAction(practice_id=world["practice"], type="t", payload={"client_id": 987654, "text": "private"}, idempotency_key=uuid4().hex))
        db.flush()
        row = db.scalar(select(PendingAction).where(PendingAction.payload["client_id"].as_integer() == 987654))
        assert row is not None and row.payload == {"client_id": 987654, "text": "private"}
        assert set(db.scalar(text("SELECT payload FROM pending_actions WHERE id = :i"), {"i": row.id})) == {"client_id", "enc"}
        db.rollback()


def test_rotating_the_key_and_encrypting_old_rows(world, monkeypatch) -> None:
    client_id = world["ids"]["client"]
    old, new = _key("k1"), _key("k2")
    base = os.environ["CLINICAL_KEYS"]
    monkeypatch.setenv("CLINICAL_KEYS", f"{old},{base}")
    with SessionLocal() as db:
        db.add(JournalEntry(client_id=client_id, text="first key"))
        db.flush()
        db.execute(text("INSERT INTO journal_entries (client_id, text, shared, created_at) VALUES (:c, 'never encrypted', false, now())"), {"c": client_id})
        db.commit()
    monkeypatch.setenv("CLINICAL_KEYS", f"{new},{old},{base}")
    reencrypt.main()
    monkeypatch.setenv("CLINICAL_KEYS", f"{new},{base}")  # the old key is gone
    with SessionLocal() as db:
        assert sorted(db.scalars(select(JournalEntry.text).where(JournalEntry.client_id == client_id))) == ["first key", "never encrypted"]
        stored = db.scalars(text("SELECT text FROM journal_entries WHERE client_id = :c"), {"c": client_id}).all()
        assert all(s.startswith("enc:k2:") for s in stored)
        monkeypatch.setenv("CLINICAL_KEYS", f"{base},{new}")  # leave the shared test database on the key the other tests use
    reencrypt.main()


def test_the_migration_lists_every_encrypted_column() -> None:
    from importlib import util

    spec = util.spec_from_file_location("m", "backend/alembic/versions/20261224_encrypt_clinical.py")
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    live = {(t, c) for t, c, _, _ in reencrypt.encrypted_columns()}
    assert {(t, c) for t, c, _, _ in module.COLUMNS} <= live
