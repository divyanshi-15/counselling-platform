"""The resource library, reviews, and files in messages."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update
from test_care_tools import kinds, pair  # noqa: F401
from test_crypto import _dump
from test_regressions import _alerts, _book, _user, web, world  # noqa: F401

from backend.app import crypto, messages
from backend.app.db import SessionLocal
from backend.app.messages import file_dir
from backend.app.models import AccountDeletion, AvailabilitySlot, Booking, MessageFile, TherapistProfile, User
from backend.scripts import reencrypt

PDF = b"%PDF-1.4\nhello from a very private letter\n%%EOF"
ARTICLE = {"title": "Slow breathing", "summary": "Two minutes, anywhere.", "body": "## Try it\n\nBreathe out for longer than you breathe in.", "language": "en", "topic": "anxiety"}


@pytest.fixture(autouse=True)
def own_folder(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))


@pytest.fixture(scope="module")
def admin():
    uid, headers = _user("admin")
    yield headers
    with SessionLocal() as db:
        db.delete(db.get_one(User, uid))
        db.commit()


@pytest.fixture
def past(pair):  # noqa: F811
    """The pair, after their first session."""
    then = datetime.now(timezone.utc) - timedelta(days=2)
    with SessionLocal() as db:
        slot = db.get_one(Booking, pair["booking"]).availability_slot_id
        db.execute(update(AvailabilitySlot).where(AvailabilitySlot.id == slot).values(starts_at=then, ends_at=then + timedelta(minutes=50)))
        db.commit()
        profile = db.scalars(select(TherapistProfile).where(TherapistProfile.user_id == pair["tid"])).one()
        return pair | {"profile": profile.id, "practice": profile.practice_id}


# ---------- resources ----------

def _add(pair, **changes):
    return web.post("/therapists/me/resources", json=ARTICLE | changes, headers=pair["therapist"])


def test_a_private_resource_reaches_only_the_client_it_is_shared_with(pair) -> None:
    rid = _add(pair).json()["id"]
    assert web.get(f"/resources/{rid}").status_code == 404 and web.get(f"/resources/{rid}", headers=pair["client"]).status_code == 404
    for _ in range(2):
        shared = web.post(f"/clients/{pair['cid']}/resources/{rid}", headers=pair["therapist"]).json()
    assert len(shared["items"]) == 1 and shared["items"][0]["opened_at"] is None and kinds(pair["client"]).count("resource") == 1
    assert [r["id"] for r in web.get("/client/resources", headers=pair["client"]).json()["items"]] == [rid]
    assert web.get(f"/resources/{rid}", headers=pair["client"]).json()["body"] == ARTICLE["body"]
    assert web.get(f"/clients/{pair['cid']}/resources", headers=pair["therapist"]).json()["items"][0]["opened_at"] is not None
    assert web.get(f"/resources/{rid}", headers=pair["other"]).status_code == 404 and web.get(f"/resources/{rid}", headers=pair["owner"]).status_code == 404
    assert rid not in {r["id"] for r in web.get("/resources").json()["items"]}


def test_public_resources_and_who_may_change_them(world) -> None:
    rid = _add(world, public=True).json()["id"]
    listed = web.get("/resources", params={"practice_id": world["practice"]}).json()["items"]
    assert [r["id"] for r in listed] == [rid] and listed[0]["body"] is None
    assert web.get(f"/resources/{rid}").json()["author"] == "Therapist"
    uid, stranger = _user("therapist")
    try:
        assert web.put(f"/therapists/me/resources/{rid}", json=ARTICLE, headers=stranger).status_code == 404
        assert web.delete(f"/therapists/me/resources/{rid}", headers=stranger).status_code == 404
        assert web.post(f"/clients/{world['ids']['client']}/resources/{rid}", headers=world["therapist"]).status_code == 403  # not their client yet
    finally:
        with SessionLocal() as db:
            db.delete(db.get_one(User, uid))
            db.commit()
    assert web.put(f"/therapists/me/resources/{rid}", json=ARTICLE, headers=world["therapist"]).json()["public"] is False
    assert web.get(f"/resources/{rid}").status_code == 404


def test_what_a_resource_may_hold(pair) -> None:
    assert _add(pair, body="This is guaranteed to cure anxiety.").status_code == 422
    assert _add(pair, body=None).status_code == 422 and _add(pair, url="https://example.org/a").status_code == 422
    for bad in ("http://example.org", "javascript:alert(1)", "https://", "https://user@example.org/"):
        assert _add(pair, body=None, url=bad).status_code == 422
    assert _add(pair, body=None, url="https://example.org/sleep").status_code == 200


# ---------- reviews ----------

def _review(past, stars=5, text="Kind and practical.", public=True, who="client"):
    return web.put(f"/therapists/{past['profile']}/reviews/mine", json={"stars": stars, "text": text, "public": public}, headers=past[who])


def _public(past) -> dict:
    return web.get(f"/therapists/{past['profile']}/reviews").json()


def test_a_review_is_public_only_after_consent_and_a_check(past, admin) -> None:
    assert _review(past, public=False).json()["status"] == "saved"
    mine = web.get("/therapists/me/reviews", headers=past["therapist"])
    assert mine.json()["items"][0]["text"] == "Kind and practical." and "client" not in mine.text and "name" not in mine.text
    assert _public(past)["items"] == [] and _dump("Kind and practical.") == []
    _review(past)
    assert _public(past)["items"] == []
    waiting = [r for r in web.get("/admin/reviews", headers=admin).json()["items"] if r["text"] == "Kind and practical."]
    rid = waiting[-1]["id"]
    web.post(f"/admin/reviews/{rid}", json={"decision": "published"}, headers=admin)
    out = _public(past)
    assert out["average"] == 5.0 and set(out["items"][0]) == {"id", "stars", "text", "month", "status"}
    assert web.get(f"/therapists/public/{past['profile']}").json()["review_count"] == 1
    _review(past, stars=1, text="Changed my mind.")  # a changed review is checked again
    assert _public(past) == {"items": [], "average": None}
    web.delete(f"/therapists/{past['profile']}/reviews/mine", headers=past["client"])
    assert web.get("/therapists/me/reviews", headers=past["therapist"]).json()["items"] == []


def test_only_people_who_had_a_session_can_review(past, admin) -> None:
    assert _review(past, who="other").status_code == 403 and _review(past, who="therapist").status_code == 403
    assert web.get("/admin/reviews", headers=past["therapist"]).status_code == 403
    _review(past, public=False)
    rid = web.get("/therapists/me/reviews", headers=past["therapist"]).json()["items"][0]["id"]
    assert web.post(f"/admin/reviews/{rid}", json={"decision": "published"}, headers=admin).status_code == 404  # the client did not ask for it


def test_an_upcoming_session_is_not_enough(pair) -> None:
    with SessionLocal() as db:
        profile = db.scalars(select(TherapistProfile.id).where(TherapistProfile.user_id == pair["tid"])).one()
    assert _review(pair | {"profile": profile}).status_code == 403


def test_a_crisis_in_a_review_is_answered_and_not_kept(past) -> None:
    before = _alerts(past["cid"])
    out = _review(past, text="Nothing helps and I want to kill myself").json()
    assert out["status"] == "crisis" and "14416" in out["message"] and _alerts(past["cid"]) == before + 1
    assert web.get("/therapists/me/reviews", headers=past["therapist"]).json()["items"] == []


# ---------- files ----------

def _send(pair, who="client", name="letter.pdf", data=PDF, text="", key="file-key-1234"):
    to = pair["tid"] if who == "client" else pair["cid"]
    return web.post(f"/messages/{to}/file", data={"key": key, "text": text}, files={"file": (name, data)}, headers=pair[who])


def _files(pair) -> list[dict]:
    return [m["file"] for m in web.get(f"/messages/{pair['cid']}", headers=pair["therapist"]).json()["items"] if m["file"]]


def test_a_file_reaches_only_the_other_person_and_is_sealed_on_disk(pair) -> None:
    for _ in range(2):  # a retry does not send it twice
        assert _send(pair, text="From my doctor").json()["status"] == "sent"
    [f] = _files(pair)
    assert f["name"] == "letter.pdf" and f["size"] == len(PDF)
    for who, other in (("therapist", "cid"), ("client", "tid")):
        got = web.get(f"/messages/{pair[other]}/files/{f['id']}", headers=pair[who])
        assert got.content == PDF and got.headers["content-disposition"].startswith("attachment") and got.headers["x-content-type-options"] == "nosniff"
    assert web.get(f"/messages/{pair['tid']}/files/{f['id']}", headers=pair["other"]).status_code == 403
    assert web.get(f"/messages/{pair['cid']}/files/{f['id']}", headers=pair["owner"]).status_code == 403
    with SessionLocal() as db:
        path = file_dir() / db.get_one(MessageFile, f["id"]).storage_key
    assert b"private letter" not in path.read_bytes() and _dump("letter.pdf") == []


def test_what_may_be_sent(pair) -> None:
    assert _send(pair, name="page.html", data=b"<script>").status_code == 415
    assert _send(pair, name="page.pdf", data=b"<script>").status_code == 415
    assert _send(pair, data=b"").status_code == 422
    assert _send(pair, data=PDF + b"0" * (5 * 1024 * 1024)).status_code == 413
    assert _send(pair, who="other").status_code == 403
    assert _files(pair) == []


def test_words_sent_with_a_file_are_checked(pair) -> None:
    before = _alerts(pair["cid"])
    out = _send(pair, text="I want to end my life").json()
    assert out["status"] == "crisis" and "14416" in out["message"] and _alerts(pair["cid"]) == before + 1
    assert _send(pair, name="I_want_to_die.pdf", key="file-key-5678").json()["status"] == "crisis"


def test_files_move_to_a_new_key_and_go_when_records_expire(pair, monkeypatch) -> None:
    from backend.app import erasure

    _send(pair)
    [f] = _files(pair)
    with SessionLocal() as db:
        path = file_dir() / db.get_one(MessageFile, f["id"]).storage_key
    old = path.read_bytes()
    key_id, secret = next(iter(crypto._keys().items()))
    fresh = {"rotated": b"r" * 32, key_id: secret}
    with monkeypatch.context() as m:
        m.setattr(crypto, "_keys", lambda: fresh)
        again = lambda: reencrypt._reseal(file_dir(), messages.FILE_PURPOSE, set())  # noqa: E731 (this folder only)
        assert again() == 1 and again() == 0
        assert path.read_bytes() != old and crypto.decrypt_bytes(path.read_bytes(), "message_file") == PDF
    path.write_bytes(old)
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.add(AccountDeletion(user_id=pair["cid"], requested_at=now, erase_after=now, erased_at=now, records_until=now))
        db.commit()
        assert erasure.purge_records(db, pair["cid"]) is True
    assert not path.exists()
