"""Cancelling and moving sessions."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_regressions import _book, _user, web, world  # noqa: F401

from backend.app import outbox
from backend.app.db import SessionLocal
from backend.app.main import app
from backend.app.models import AvailabilitySlot, Booking, Practice, TherapistProfile


@pytest.fixture
def mail(monkeypatch):
    sent: list[dict] = []
    monkeypatch.setenv("SMTP_HOST", "mail.example.com")
    monkeypatch.setitem(outbox.SENDERS, "email", lambda p: sent.append(p) or outbox.Result("sent"))
    return sent


def _open(world) -> list[int]:
    return [i["id"] for i in web.get(f"/therapists/{world['profile']}/availability").json()["items"]]


def _move_start(slot_id: int, start: datetime) -> None:
    with SessionLocal() as db:
        db.query(AvailabilitySlot).filter(AvailabilitySlot.id == slot_id).update({"starts_at": start, "ends_at": start + timedelta(minutes=50)})
        db.commit()


def test_client_cancel_frees_the_slot_for_someone_else(world, mail) -> None:
    booking = _book(world).json()["id"]
    mail.clear()
    url = f"/bookings/{booking}/cancel"
    assert web.post(url, headers=world["other"]).status_code in (403, 404)
    assert web.post(url, headers=world["owner"]).status_code == 403  # under row-level security another client's booking is simply not found
    r = web.post(url, headers=world["client"])
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert web.post(url, headers=world["client"]).status_code == 200  # repeat: same answer, nothing sent again
    assert len(mail) == 2 and all("cancelled" in m["subject"] for m in mail)
    assert world["slots"][0] in _open(world)
    assert _book(world, "other").status_code == 200
    assert world["slots"][0] not in _open(world)
    assert web.get("/client/dashboard", headers=world["client"]).json()["upcoming_session"] is None


def test_a_cancelled_booking_gives_no_access(world) -> None:
    booking, client_id = _book(world).json()["id"], world["ids"]["client"]
    assert web.get(f"/clients/{client_id}/journal", headers=world["therapist"]).status_code == 200
    web.post(f"/bookings/{booking}/cancel", headers=world["client"])
    assert web.get(f"/clients/{client_id}/journal", headers=world["therapist"]).status_code == 403
    for path in ("room", "intake-form", "intake-response"):
        for who in ("client", "therapist"):
            assert web.get(f"/bookings/{booking}/{path}", headers=world[who]).status_code == 409, (path, who)


def test_therapist_cancel_takes_the_time_off_sale_until_they_offer_it_again(world, mail) -> None:
    booking = _book(world).json()
    assert web.post(f"/bookings/{booking['id']}/cancel", headers=world["therapist"]).status_code == 200
    assert world["slots"][0] not in _open(world) and _book(world, "other").status_code == 409
    mine = web.get("/therapists/me/availability", headers=world["therapist"]).json()["items"]
    assert world["slots"][0] not in [s["id"] for s in mine]
    again = web.post("/therapists/me/availability", json={"starts_at": booking["starts_at"], "ends_at": booking["ends_at"]}, headers=world["therapist"])
    assert again.status_code == 200 and world["slots"][0] in _open(world)


def test_removing_a_slot_keeps_a_cancelled_bookings_history(world) -> None:
    booking = _book(world).json()["id"]
    url = f"/therapists/me/availability/{world['slots'][0]}"
    assert web.delete(url, headers=world["therapist"]).status_code == 409
    web.post(f"/bookings/{booking}/cancel", headers=world["client"])
    assert web.delete(url, headers=world["therapist"]).status_code == 204
    with SessionLocal() as db:
        assert db.get(Booking, booking) is not None
    assert world["slots"][0] not in _open(world)


def test_clients_cannot_change_a_session_at_the_last_minute_but_therapists_can(world, monkeypatch) -> None:
    booking = _book(world).json()["id"]
    _move_start(world["slots"][0], datetime.now(timezone.utc) + timedelta(hours=3))
    for r in (web.post(f"/bookings/{booking}/cancel", headers=world["client"]),
              web.post(f"/bookings/{booking}/reschedule", json={"availability_slot_id": world["slots"][1]}, headers=world["client"])):
        assert r.status_code == 409 and "12 hours" in r.json()["detail"]
    assert web.get("/client/dashboard", headers=world["client"]).json()["upcoming_session"]["can_change"] is False
    assert web.post(f"/bookings/{booking}/cancel", headers=world["therapist"]).status_code == 200


def test_a_started_session_cannot_be_cancelled(world) -> None:
    booking = _book(world).json()["id"]
    _move_start(world["slots"][0], datetime.now(timezone.utc) - timedelta(minutes=5))
    assert web.post(f"/bookings/{booking}/cancel", headers=world["therapist"]).status_code == 409


def test_reschedule_keeps_the_intake_and_room_and_swaps_the_slots(world, mail) -> None:
    booking = _book(world).json()["id"]
    web.post(f"/bookings/{booking}/intake-response", json={"answers": {"goals": "sleep", "history": "none"}}, headers=world["client"])
    room = web.get(f"/bookings/{booking}/room", headers=world["client"]).json()
    mail.clear()
    r = web.post(f"/bookings/{booking}/reschedule", json={"availability_slot_id": world["slots"][1]}, headers=world["client"])
    assert r.status_code == 200, r.text
    assert _open(world) == [world["slots"][0]] and len(mail) == 2
    assert web.get(f"/bookings/{booking}/room", headers=world["client"]).json() == room
    assert web.get(f"/bookings/{booking}/intake-response", headers=world["therapist"]).json()["answers"]["goals"] == "sleep"
    assert web.post(f"/bookings/{booking}/reschedule", json={"availability_slot_id": world["slots"][0]}, headers=world["other"]).status_code in (403, 404)


def test_reschedule_refuses_taken_slots_and_other_therapists(world) -> None:
    booking = _book(world).json()["id"]
    assert _book(world, "other", 1).status_code == 200
    assert web.post(f"/bookings/{booking}/reschedule", json={"availability_slot_id": world["slots"][1]}, headers=world["client"]).status_code == 409
    colleague = _user("therapist")[0]
    with SessionLocal() as db:
        p = TherapistProfile(user_id=colleague, practice_id=world["practice"], verified=True)
        db.add(p)
        db.flush()
        start = datetime.now(timezone.utc) + timedelta(days=4)
        slot = AvailabilitySlot(therapist_id=p.id, starts_at=start, ends_at=start + timedelta(minutes=50))
        db.add(slot)
        db.commit()
        other_slot = slot.id
    assert web.post(f"/bookings/{booking}/reschedule", json={"availability_slot_id": other_slot}, headers=world["client"]).status_code == 422


def test_two_people_cannot_get_one_slot_however_close_the_race(world) -> None:
    def go(who):
        return TestClient(app).post("/bookings", json={"availability_slot_id": world["slots"][0]}, headers=world[who]).status_code

    with ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(go, ["client", "other"] * 3))
    assert sorted(codes) == [200] + [409] * 5
    with SessionLocal() as db:
        assert len(db.scalars(select(Booking).where(Booking.availability_slot_id == world["slots"][0])).all()) == 1
