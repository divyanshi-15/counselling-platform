"""Defects found in review. Each test reproduces one; keep them so the behaviour cannot come back."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from backend.app import safety
from backend.app.auth import create_access_token, hash_password
from backend.app.db import SessionLocal
from backend.app.main import app
from backend.app.models import Alert, AvailabilitySlot, Booking, IntakeForm, IntakeResponse, OutboxEvent, Practice, TherapistProfile, User

web = TestClient(app)


def _user(role: str) -> tuple[int, dict[str, str]]:
    with SessionLocal() as db:
        u = User(email=f"{role}-{uuid4().hex}@example.com", password_hash=hash_password("secret1234"), role=role, language="en", name=role.title())
        db.add(u)
        db.commit()
        return u.id, {"Authorization": f"Bearer {create_access_token(u.email, u.role)}"}


@pytest.fixture
def world():
    ids = {k: _user(r) for k, r in (("owner", "practice_owner"), ("therapist", "therapist"), ("client", "client"), ("other", "client"))}
    with SessionLocal() as db:
        practice = Practice(name="Regression Practice", slug=f"regression-{uuid4().hex}", owner_id=ids["owner"][0], status="published",
                            verified=True, verification_status="verified", page_json=json.dumps({"tagline": "Approved text"}))
        db.add(practice)
        db.flush()
        profile = TherapistProfile(user_id=ids["therapist"][0], practice_id=practice.id, languages=["en"], approaches=["CBT"], fee=1500, verified=True)
        db.add(profile)
        db.flush()
        start = datetime.now(timezone.utc) + timedelta(days=2)
        slots = [AvailabilitySlot(therapist_id=profile.id, starts_at=start + timedelta(hours=i), ends_at=start + timedelta(hours=i, minutes=50)) for i in range(2)]
        db.add_all([*slots, IntakeForm(therapist_id=profile.id, fields_json=[
            {"id": "goals", "label": "Goals", "required": True}, {"id": "history", "label": "History", "required": True}])])
        db.commit()
        out = {k: v[1] for k, v in ids.items()} | {"ids": {k: v[0] for k, v in ids.items()}, "practice": practice.id, "profile": profile.id,
                                                   "slots": [s.id for s in slots]}
    yield out
    with SessionLocal() as db:
        db.execute(delete(User).where(User.id.in_([v[0] for v in ids.values()])))
        db.execute(delete(Practice).where(Practice.id == out["practice"]))
        db.commit()


def _book(world, who="client", slot=0):
    return web.post("/bookings", json={"availability_slot_id": world["slots"][slot]}, headers=world[who])


def _alerts(client_id: int) -> int:
    with SessionLocal() as db:
        return len(db.scalars(select(Alert).where(Alert.client_id == client_id, Alert.priority == "high")).all())


def test_ai_draft_never_changes_the_live_page_before_approval(world, monkeypatch) -> None:
    page = {"tagline": "Unreviewed AI text", "about": "x"}
    monkeypatch.setattr("backend.app.main.run_launch_agent", lambda _: {"page": page, "run_id": "r1", "agent_runs": []})
    r = web.post(f"/practices/{world['practice']}/draft-with-agent", json={}, headers=world["owner"])
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        assert json.loads(db.get(Practice, world["practice"]).page_json)["tagline"] == "Approved text"
    action = r.json()["pending_action"]
    assert web.post(f"/pending-actions/{action['id']}/approve", headers=world["owner"] | {"Idempotency-Key": action["idempotency_key"]}).status_code == 200
    with SessionLocal() as db:
        assert json.loads(db.get(Practice, world["practice"]).page_json)["tagline"] == "Unreviewed AI text"


@pytest.mark.parametrize("viewer", ["anon", "other", "client"])
def test_a_booked_slot_is_never_offered_to_anyone(world, viewer) -> None:
    """Row-level security hides other clients' bookings, so the filter must not depend on the viewer seeing them."""
    assert _book(world).status_code == 200
    r = web.get(f"/therapists/{world['profile']}/availability", headers={} if viewer == "anon" else world[viewer])
    assert [i["id"] for i in r.json()["items"]] == [world["slots"][1]]


def test_client_keeps_their_session_while_it_is_running(world) -> None:
    booking = _book(world).json()["id"]
    with SessionLocal() as db:
        now = datetime.now(timezone.utc)
        db.query(AvailabilitySlot).filter(AvailabilitySlot.id == world["slots"][0]).update({"starts_at": now - timedelta(minutes=10), "ends_at": now + timedelta(minutes=40)})
        db.commit()
    assert web.get("/client/dashboard", headers=world["client"]).json()["upcoming_session"]["id"] == booking


def test_client_keeps_their_session_when_the_practice_is_unlisted(world) -> None:
    booking = _book(world).json()["id"]
    with SessionLocal() as db:
        db.query(Practice).filter(Practice.id == world["practice"]).update({"verified": False, "status": "draft"})
        db.commit()
    assert web.get("/client/dashboard", headers=world["client"]).json()["upcoming_session"]["id"] == booking


def test_incomplete_intake_with_crisis_text_still_gets_the_fixed_message(world) -> None:
    booking = _book(world).json()["id"]
    r = web.post(f"/bookings/{booking}/intake-response", json={"answers": {"goals": "I want to end my life"}}, headers=world["client"])
    assert r.status_code == 200 and "14416" in r.json()["safety"]["message"]
    assert _alerts(world["ids"]["client"]) == 1
    # a second, already-submitted intake gets it too
    web.post(f"/bookings/{booking}/intake-response", json={"answers": {"goals": "sleep", "history": "none"}}, headers=world["client"])
    r = web.post(f"/bookings/{booking}/intake-response", json={"answers": {"goals": "I want to kill myself", "history": "none"}}, headers=world["client"])
    assert r.status_code == 200 and "14416" in r.json()["safety"]["message"]
    assert _alerts(world["ids"]["client"]) == 2
    with SessionLocal() as db:
        assert db.scalar(select(IntakeResponse).where(IntakeResponse.booking_id == booking)).answers_json["goals"] == "sleep"


def test_crisis_message_only_claims_an_alert_when_one_was_raised(world) -> None:
    body = {"name": "A", "email": "a@example.com", "message": "I want to end my life"}
    for path, extra in (("/contact", {}), ("/practices/contact", {"practice": "P"})):
        message = web.post(path, json=body | extra, headers={"Idempotency-Key": uuid4().hex}).json()["message"]
        assert "14416" in message and "therapist has been alerted" not in message, path
    # signed in, but with no therapist to alert
    key = {"Idempotency-Key": uuid4().hex}
    for call in (lambda: web.post("/client/journal", json={"text": "I want to end my life"}, headers=world["other"] | key),
                 lambda: web.post("/client/brain-dump", json={"text": "I want to end my life"}, headers=world["other"] | key)):
        message = call().json()["message"]
        assert "14416" in message and "therapist has been alerted" not in message
    _book(world)
    assert "therapist has been alerted" in web.post("/client/journal", json={"text": "I want to end my life"},
                                                    headers=world["client"] | {"Idempotency-Key": uuid4().hex}).json()["message"]


@pytest.mark.parametrize("text", ["self-harm", "self‑harming again", "killing myself", "ending my life", "hurting myself", "I just want to die",
                                  "wanna die", "kill my​self", "harming myself", "I WANT TO DIE!!", "mar​na chahta hoon"])
def test_layer_one_catches_common_variants_without_the_classifier(text) -> None:
    assert safety.risk_check(text)["flagged"], text


@pytest.mark.parametrize("text", ["I want to diet better", "secure attachment", "my dying plant needs water", "I was cutting vegetables myself"])
def test_layer_one_does_not_fire_on_ordinary_text(text) -> None:
    assert not safety.risk_check(text)["flagged"], text


def test_claims_check_matches_whole_words() -> None:
    assert safety.check_claims("Specialises in secure attachment for insecure teens")
    assert not safety.check_claims("We cure anxiety")
    assert not safety.check_claims("100% success, guaranteed results")


def test_booking_confirmations_go_through_the_outbox(world, monkeypatch) -> None:
    """SMTP on 465 needs implicit TLS and a timeout; the outbox transport has both, a direct smtplib.SMTP call hangs the request."""
    sent = []
    monkeypatch.setenv("SMTP_HOST", "mail.example.com")
    monkeypatch.setitem(__import__("backend.app.outbox", fromlist=["SENDERS"]).SENDERS, "email",
                        lambda p: sent.append(p) or __import__("backend.app.outbox", fromlist=["Result"]).Result("sent"))
    monkeypatch.setattr("smtplib.SMTP", lambda *a, **k: pytest.fail("direct SMTP connection"))
    r = _book(world)
    assert r.status_code == 200 and r.json()["confirmation_email"] == "sent"
    assert len(sent) == 2 and all("Regression Practice" in p["body"] for p in sent)
    with SessionLocal() as db:
        keys = db.scalars(select(OutboxEvent.idempotency_key).where(OutboxEvent.idempotency_key.like(f"booking:{r.json()['id']}:%"))).all()
        assert len(keys) == 2
        assert db.scalar(select(Booking).where(Booking.id == r.json()["id"])) is not None


def test_practice_enquiry_is_saved_and_reaches_only_that_owner(world, monkeypatch) -> None:
    from backend.app import outbox

    sent = []
    monkeypatch.setitem(outbox.SENDERS, "email", lambda p: sent.append(p) or outbox.Result("not_configured"))
    with SessionLocal() as db:
        slug = db.get(Practice, world["practice"]).slug
        owner_email = db.get(User, world["ids"]["owner"]).email
    body = {"name": "Asha\r\nBcc: x@example.com", "email": "asha@example.com", "practice": "Regression Practice", "slug": slug, "message": "Evening slots?"}
    key = {"Idempotency-Key": uuid4().hex}
    first, replay = (web.post("/practices/contact", json=body, headers=key) for _ in range(2))
    assert first.status_code == replay.status_code == 200 and first.json() == replay.json() and "demo" not in first.text
    assert [p["to"] for p in sent] == [owner_email]
    url = f"/owner/practices/{world['practice']}/enquiries"
    [item] = web.get(url, headers=world["owner"]).json()  # saved although email is not configured
    assert item["message"] == "Evening slots?" and "\n" not in item["name"]
    assert web.get(url, headers=world["therapist"]).status_code == 403 and web.get(url, headers=world["client"]).status_code == 403
    other_owner = _user("practice_owner")
    assert web.get(url, headers=other_owner[1]).status_code == 404
    assert web.post("/practices/contact", json=body | {"slug": "no-such-practice"}).status_code == 404
