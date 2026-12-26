"""The front desk books and takes payments, and never sees anything clinical."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update
from test_regressions import _book, _user, web, world  # noqa: F401

from backend.app.db import SessionLocal
from backend.app.models import AuditLog, AvailabilitySlot, Booking, Invoice, Notification, Practice, PracticeStaff, User


def _invite(world, email):
    return web.post(f"/owner/practices/{world['practice']}/front-desk", json={"email": email}, headers=world["owner"])


@pytest.fixture
def desk(world):
    email = f"desk-{uuid4().hex}@example.com"
    token = _invite(world, email).json()["link"].split("token=")[1]
    assert web.post("/desk/invitation", json={"token": token}).json() == {"practice": "Regression Practice", "email": email}
    r = web.post("/desk/invitation/accept", json={"token": token, "name": "Asha", "password": "secret12345"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "front_desk"
    cookie = {"Cookie": f"access_token={r.cookies['access_token']}"}
    web.cookies.clear()
    yield {"h": cookie, "email": email, "token": token}
    with SessionLocal() as db:
        db.execute(delete(User).where(User.email == email))
        db.commit()


def _day(world) -> str:
    return (datetime.now(timezone(timedelta(hours=5, minutes=30))) + timedelta(days=2)).date().isoformat()


def _pay_on_booking(world):
    with SessionLocal() as db:
        db.execute(update(Practice).where(Practice.id == world["practice"]).values(billing={"invoice_on_booking": True, "late_cancel_percent": 50}))
        db.commit()


def test_the_desk_books_moves_cancels_and_takes_the_money(world, desk) -> None:
    _pay_on_booking(world)
    cid = world["ids"]["client"]
    assert web.get("/desk/clients?q=cli", headers=desk["h"]).json()["items"] == []  # nobody has been here yet
    assert web.post("/desk/bookings", json={"client_id": cid, "availability_slot_id": world["slots"][1]}, headers=desk["h"]).status_code == 404
    _book(world)
    assert [c["id"] for c in web.get("/desk/clients?q=cli", headers=desk["h"]).json()["items"]] == [cid]
    made = web.post("/desk/bookings", json={"client_id": cid, "availability_slot_id": world["slots"][1]}, headers=desk["h"])
    assert made.status_code == 200, made.text
    with SessionLocal() as db:
        assert db.scalar(select(Notification.id).where(Notification.user_id == cid, Notification.kind == "session_booked"))
        spare = AvailabilitySlot(therapist_id=world["profile"], starts_at=datetime.now(timezone.utc) + timedelta(days=2, hours=5), ends_at=datetime.now(timezone.utc) + timedelta(days=2, hours=6))
        db.add(spare)
        db.commit()
        spare_id = spare.id
    assert web.post(f"/desk/bookings/{made.json()['id']}/move", json={"availability_slot_id": spare_id}, headers=desk["h"]).status_code == 200
    invoices = web.get("/desk/invoices", headers=desk["h"]).json()["items"]
    assert len(invoices) == 2 and "description" not in invoices[0]
    left = web.post(f"/desk/invoices/{invoices[0]['id']}/paid", json={"method": "cash"}, headers=desk["h"]).json()["items"]
    assert len(left) == 1
    first = left[0]
    with SessionLocal() as db:
        booking = db.get_one(Invoice, first["id"]).booking_id
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "invoice.paid", AuditLog.entity_id == invoices[0]["id"]))
    assert web.post(f"/desk/bookings/{booking}/cancel", headers=desk["h"]).status_code == 200
    with SessionLocal() as db:
        assert db.get_one(Invoice, first["id"]).status == "void"  # no late fee when the practice cancels
    assert world["slots"][0] in [s["id"] for s in web.get(f"/desk/openings?therapist_id={world['profile']}", headers=desk["h"]).json()["items"]]


def test_the_day_shows_names_times_and_money_only(world, desk) -> None:
    _pay_on_booking(world)
    with SessionLocal() as db:  # keep both sessions on one Indian day whatever the time is now
        noon = datetime.fromisoformat(_day(world) + "T12:00:00+05:30")
        db.execute(update(AvailabilitySlot).where(AvailabilitySlot.id == world["slots"][0]).values(starts_at=noon, ends_at=noon + timedelta(minutes=50)))
        db.commit()
    _book(world)
    page = web.get(f"/desk/day?day={_day(world)}", headers=desk["h"]).json()
    one = page["sessions"][0]
    assert (one["client"], one["money"], one["amount"], one["can_change"]) == ("Client", "due", 150_000, True)
    assert set(one) == {"id", "starts_at", "ends_at", "therapist_id", "therapist", "client_id", "client", "status", "can_change", "money", "invoice_id", "amount"}


def test_the_desk_reaches_nothing_clinical_and_no_other_practice(world, desk) -> None:
    booking, cid = _book(world).json()["id"], world["ids"]["client"]
    for path in (f"/bookings/{booking}/session-notes", f"/bookings/{booking}/intake-response", f"/clients/{cid}/screenings", f"/clients/{cid}/invoices", "/messages", f"/bookings/{booking}/call",
                 f"/owner/practices/{world['practice']}/invoices", "/therapists/me/bookings", "/admin/activity"):
        assert web.get(path, headers=desk["h"]).status_code in (403, 404, 405), path
    with SessionLocal() as db:
        other = Practice(name="Other", slug=f"other-{uuid4().hex}", owner_id=world["ids"]["owner"], status="published", verified=True)
        db.add(other)
        db.flush()
        other_id = other.id
        db.execute(update(Booking).where(Booking.id == booking).values(practice_id=other_id))
        db.commit()
    try:
        assert web.post(f"/desk/bookings/{booking}/cancel", headers=desk["h"]).status_code == 404
        assert web.get("/desk/clients?q=client", headers=desk["h"]).json()["items"] == []
    finally:
        with SessionLocal() as db:
            db.execute(delete(Booking).where(Booking.id == booking))
            db.execute(delete(Practice).where(Practice.id == other_id))
            db.commit()
    for who in ("client", "therapist", "owner"):
        assert web.get("/desk/day", headers=world[who]).status_code == 403


def test_an_invitation_works_once_and_removal_ends_access_at_once(world, desk) -> None:
    assert web.post("/desk/invitation/accept", json={"token": desk["token"], "name": "X", "password": "secret12345"}).status_code == 410
    base = f"/owner/practices/{world['practice']}/front-desk"
    assert web.get(base, headers=world["therapist"]).status_code == 403
    stranger = _user("practice_owner")
    assert web.get(base, headers=stranger[1]).status_code == 403
    person = web.get(base, headers=world["owner"]).json()["items"][0]
    assert person["status"] == "active" and person["name"] == "Asha"
    assert web.delete(f"{base}/{person['id']}", headers=stranger[1]).status_code == 403
    assert web.delete(f"{base}/{person['id']}", headers=world["owner"]).status_code == 204
    assert web.get("/desk/day", headers=desk["h"]).status_code == 401
    again = web.post("/auth/login", json={"email": desk["email"], "password": "secret12345"})
    web.cookies.clear()
    assert web.get("/desk/day", headers={"Cookie": f"access_token={again.cookies['access_token']}"}).status_code == 403


def test_a_new_invitation_replaces_the_old_one_and_accounts_are_not_taken_over(world) -> None:
    email = f"desk-{uuid4().hex}@example.com"
    old = _invite(world, email).json()["link"].split("token=")[1]
    _invite(world, email)
    assert web.post("/desk/invitation", json={"token": old}).status_code == 410
    with SessionLocal() as db:
        assert db.query(PracticeStaff).filter_by(email=email).count() == 1
        taken = db.get_one(User, world["ids"]["client"]).email
    assert _invite(world, taken).status_code == 409
    assert web.post("/auth/register", json={"email": f"x-{uuid4().hex}@example.com", "password": "secret12345", "role": "front_desk"}).status_code == 422
