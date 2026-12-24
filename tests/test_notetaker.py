"""The note-taker: nothing is recorded without the client's yes, and nothing it writes is a record without the therapist's."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update
from test_crypto import _dump
from test_regressions import _alerts, _book, _user, web, world  # noqa: F401

from backend.app import fake_llm, notetaker, transcribe
from backend.app.db import SessionLocal
from backend.app.models import ConsentRecord, SessionRecording, TherapySession

GOOD = fake_llm.complete("You draft session notes", "")


@pytest.fixture
def call(world, tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(notetaker, "call_model", lambda *a, **k: GOOD)
    booking = _book(world).json()["id"]

    def send(path, who="therapist", **kw):
        return web.post(f"/bookings/{booking}/note-taker/{path}", headers=world[who], **kw)
    send.booking, send.files = booking, lambda: [p for p in tmp_path.rglob("*") if p.is_file()]
    return send


def start(call) -> None:
    assert call("request").json()["status"] == "requested"
    assert call("consent", "client", json={"granted": True}).json()["status"] == "recording"
    assert call("part").json()["part"] == 1


def piece(call, seq: int, data: bytes = b"sound-of-a-voice", part: int = 1):
    return call(f"audio?part={part}&seq={seq}", content=data)


def read(call, world):
    return web.get(f"/bookings/{call.booking}/note-taker", headers=world["therapist"]).json()


def test_nothing_is_recorded_without_the_clients_yes(call, world) -> None:
    assert call("consent", "client", json={"granted": True}).status_code == 409  # not asked yet
    call("request")
    assert call("part").status_code == 409 and piece(call, 0).status_code == 409
    assert call("consent", "therapist", json={"granted": True}).status_code == 403  # nobody can agree for them
    assert call("consent", "client", json={"granted": False}).json()["status"] == "declined"
    assert call("part").status_code == 409
    with SessionLocal() as db:
        rows = db.scalars(select(ConsentRecord).where(ConsentRecord.user_id == world["ids"]["client"])).all()
        assert [(r.kind, r.granted) for r in rows] == [("note_taker", False)]


def test_from_sound_to_an_accepted_note(call, world) -> None:
    start(call)
    assert piece(call, 0).status_code == 200 and piece(call, 1).status_code == 200
    assert len(call.files()) == 2 and all(b"sound-of-a-voice" not in p.read_bytes() for p in call.files())
    assert call("finish").json()["status"] == "ready"  # the job runs inline in tests
    assert call.files() == []  # the sound is gone once it is text
    out = read(call, world)
    assert out["draft"]["agreed"][0]["lines"] == [2, 3] and "Client reported:" in out["draft_text"] and len(out["transcript"]) == 4
    assert _dump("writing my worries down in the evening helped") == []  # encrypted at rest
    assert web.get(f"/bookings/{call.booking}/session-notes", headers=world["therapist"]).status_code == 404  # a draft is not a record
    saved = call("accept", json={"text": "Edited by me."}).json()
    assert saved["raw_notes"] == "Edited by me." and saved["source"] == "ai_assisted"
    after = read(call, world)
    assert after["status"] == "accepted" and after["draft"] is None and after["transcript"] == []
    assert call("discard").status_code == 409


def test_the_client_can_stop_it_at_any_point(call, world) -> None:
    start(call)
    piece(call, 0)
    assert call("consent", "client", json={"granted": False}).json()["status"] == "withdrawn"
    assert call.files() == [] and piece(call, 1).status_code == 409 and call("finish").json()["status"] == "withdrawn"
    call("request")
    call("consent", "client", json={"granted": True})
    call("part")
    piece(call, 0)
    call("finish")
    assert read(call, world)["transcript"]
    call("consent", "client", json={"granted": False})  # even after the transcript exists
    out = read(call, world)
    assert out["transcript"] == [] and out["draft"] is None and out["status"] == "withdrawn"


def test_words_of_risk_raise_an_alert_and_skip_the_model(call, world, monkeypatch) -> None:
    monkeypatch.setattr(transcribe, "transcribe", lambda files: [{"t": 1, "who": "client", "text": "I want to end my life"}])
    monkeypatch.setattr(notetaker, "call_model", lambda *a, **k: pytest.fail("no model call after a safety hit"))
    start(call)
    piece(call, 0)
    call("finish")
    out = read(call, world)
    assert out["risk_flag"] and out["draft"] is None and out["transcript"] and "risk" in out["message"]
    assert _alerts(world["ids"]["client"]) == 1
    monkeypatch.setattr(transcribe, "transcribe", lambda files: [{"t": 1, "who": "therapist", "text": "Have you ever wanted to end your life?"}])


@pytest.mark.parametrize("bad", [
    {"summary": "Has major depressive disorder."}, {"summary": "Discussed starting sertraline."},
    {"summary": "x", "agreed": [{"text": "made up", "lines": [99]}]}, {"summary": "x", "client_reported": [{"text": "said by the therapist", "lines": [0]}]},
    {"summary": "x", "discussed": [{"text": "no source", "lines": []}]},
])
def test_an_unsafe_or_unsupported_draft_is_never_shown(call, world, monkeypatch, bad) -> None:
    monkeypatch.setattr(notetaker, "call_model", lambda *a, **k: json.dumps({"discussed": [], "client_reported": [], "agreed": []} | bad))
    start(call)
    piece(call, 0)
    call("finish")
    out = read(call, world)
    assert out["draft"] is None and "did not pass" in out["message"] and out["transcript"]


def test_without_ai_the_transcript_is_still_there(call, world, monkeypatch) -> None:
    monkeypatch.setattr(notetaker, "call_model", lambda *a, **k: None)
    start(call)
    piece(call, 0)
    call("finish")
    out = read(call, world)
    assert out["status"] == "ready" and out["draft"] is None and "unavailable" in out["message"] and out["transcript"]


def test_other_people_cannot_reach_it(call, world) -> None:
    start(call)
    stranger = _user("therapist")[1]
    url = f"/bookings/{call.booking}/note-taker"
    assert web.get(url, headers=stranger).status_code in (403, 404)
    for who in ("client", "other", "owner"):
        assert web.get(url, headers=world[who]).status_code in (403, 404)
        assert call("accept", who, json={"text": "x"}).status_code in (403, 404)
    assert call("consent", "other", json={"granted": True}).status_code in (403, 404)


def test_limits_and_an_empty_recording(call, world, monkeypatch) -> None:
    start(call)
    assert piece(call, 0, part=2).status_code == 409  # a part that was never started
    monkeypatch.setattr(notetaker, "MAX_PIECE", 5)
    assert piece(call, 0).status_code == 413
    assert call("finish").json()["status"] == "failed"


def test_an_abandoned_recording_is_used_and_old_audio_never_lingers(call, world) -> None:
    start(call)
    piece(call, 0)
    later = datetime.now(timezone.utc) + timedelta(hours=1)
    assert notetaker.sweep(later) == 1
    assert read(call, world)["status"] == "ready"
    with SessionLocal() as db:
        db.execute(update(SessionRecording).where(SessionRecording.booking_id == call.booking).values(status="processing", transcript=None))
        rid = db.scalar(select(SessionRecording.id).where(SessionRecording.booking_id == call.booking))
        db.commit()
    notetaker._write_piece(rid, 1, 0, b"left over")
    notetaker.sweep(datetime.now(timezone.utc) + timedelta(days=2))
    assert call.files() == [] and read(call, world)["status"] == "failed"


def test_fake_transcripts_are_refused_in_production(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEMO_MODE", "0")
    with pytest.raises(RuntimeError):
        transcribe.assert_safe_config()
