"""Two things at the same moment, and people who move or leave: found by trying to break the platform."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update
from test_care_tools import pair  # noqa: F401
from test_payments_online import _invoice_of, _offer, _open, _package, _reserve, _slot, shop  # noqa: F401
from test_practice_money_and_calendar import bill, office, settings  # noqa: F401
from test_regressions import _user, web, world  # noqa: F401

from backend.app.db import SessionLocal
from backend.app.erasure import erase
from backend.app.models import AccountDeletion, AvailabilitySlot, Booking, ClientPackage, Invoice, Practice, TherapistProfile, User


def at_once(*calls) -> list:
    with ThreadPoolExecutor(len(calls)) as pool:
        return [f.result() for f in [pool.submit(c) for c in calls]]


def _bought(shop) -> int:
    inv = web.post(f"/packages/{_offer(shop, sessions=5, price='5000').json()['id']}/buy", json={"key": "buy-key-race"}, headers=shop["client"]).json()["invoice_id"]
    web.post(f"/invoices/{inv}/confirm", json={"method": "upi"}, headers=shop["therapist"])
    return inv


# ---------- money ----------

def test_money_that_arrives_during_a_cancel_is_never_voided(shop) -> None:
    settings(shop, invoice_on_booking=True)
    for day in range(5, 9):
        booking = _reserve(shop, _slot(shop, timedelta(days=day)))
        inv = _invoice_of(booking).id
        shop["provider"].pay(_open(shop, inv))
        at_once(lambda i=inv: web.post(f"/invoices/{i}/checkout/check", headers=shop["client"]), lambda b=booking: web.post(f"/bookings/{b}/cancel", headers=shop["client"]))
        with SessionLocal() as db:
            row = db.get_one(Invoice, inv)
            assert not (row.status == "void" and row.paid_at), "a paid invoice was voided"


def test_cancelling_many_times_at_once_gives_one_session_back(shop) -> None:
    _bought(shop)
    first = _reserve(shop, _slot(shop, timedelta(days=5)))
    _reserve(shop, _slot(shop, timedelta(days=6)))
    codes = {r.status_code for r in at_once(*[lambda: web.post(f"/bookings/{first}/cancel", headers=shop["client"])] * 4)}
    assert codes == {200} and _package(shop)["left"] == 4


def test_a_partly_refunded_package_loses_the_sessions_that_were_refunded(shop) -> None:
    inv = _bought(shop)
    _reserve(shop, _slot(shop, timedelta(days=5)))
    ask = lambda **more: web.post(f"/invoices/{inv}/refund", json={"amount": "2000", "key": "refund-key-1", "method": "upi"} | more, headers=shop["therapist"])  # noqa: E731
    assert "4 unused" in ask().json()["detail"] and ask(sessions=5).status_code == 422
    assert ask(sessions=2).json()["package_left"] == 2 and _package(shop)["left"] == 2
    assert ask(sessions=2).status_code == 200 and _package(shop)["left"] == 2  # the same request again
    ask(amount="3000", key="refund-key-2")
    with SessionLocal() as db:
        package = db.scalars(select(ClientPackage).where(ClientPackage.invoice_id == inv)).one()
        assert package.sessions == package.used == 1


def test_a_refused_refund_can_be_tried_again_and_never_looks_done(shop) -> None:
    inv = bill(shop, "500").json()["id"]
    shop["provider"].pay(_open(shop, inv))
    web.post(f"/invoices/{inv}/checkout/check", headers=shop["client"])
    ask = lambda: web.post(f"/invoices/{inv}/refund", json={"amount": "500", "key": "refund-again", "method": "online"}, headers=shop["therapist"])  # noqa: E731
    shop["provider"].fail = "refuse"
    assert [ask().status_code for _ in range(2)] == [502, 502]
    shop["provider"].fail = None
    assert ask().json()["status"] == "refunded"


def test_a_moved_session_keeps_to_its_package_and_its_invoice_date(shop) -> None:
    settings(shop, invoice_on_booking=True)
    plain = _reserve(shop, _slot(shop, timedelta(days=5)))
    later = _slot(shop, timedelta(days=20))
    web.post(f"/bookings/{plain}/reschedule", json={"availability_slot_id": later}, headers=shop["client"])
    assert _invoice_of(plain).due_on >= (datetime.now(timezone.utc) + timedelta(days=19)).date()
    inv = _bought(shop)
    covered = _reserve(shop, _slot(shop, timedelta(days=6)))
    with SessionLocal() as db:
        db.execute(update(ClientPackage).where(ClientPackage.invoice_id == inv).values(expires_on=(datetime.now(timezone.utc) + timedelta(days=10)).date()))
        db.commit()
    out = web.post(f"/bookings/{covered}/reschedule", json={"availability_slot_id": _slot(shop, timedelta(days=30))}, headers=shop["client"])
    assert out.status_code == 409 and "package" in out.json()["detail"]


# ---------- calendar ----------

def test_time_off_and_a_booking_at_once_cannot_both_win(shop) -> None:
    for day in range(10, 16):
        slot = _slot(shop, timedelta(days=day))
        with SessionLocal() as db:
            on = db.get_one(AvailabilitySlot, slot).starts_at.astimezone(timezone(timedelta(hours=5, minutes=30))).date().isoformat()
        booked, off = at_once(lambda s=slot: web.post("/bookings", json={"availability_slot_id": s}, headers=shop["client"]),
                              lambda d=on: web.post("/therapists/me/availability/time-off", json={"first_day": d, "last_day": d}, headers=shop["therapist"]))
        assert (booked.status_code == 200) == (off.json()["booked"] == 1), (booked.text, off.text)


def test_slots_may_not_overlap(shop) -> None:
    at = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=40)
    add = lambda start: web.post("/therapists/me/availability", json={"starts_at": start.isoformat(), "ends_at": (start + timedelta(minutes=50)).isoformat()}, headers=shop["therapist"])  # noqa: E731
    assert [add(at + timedelta(minutes=m)).status_code for m in (0, 20, 50)] == [200, 409, 200]


# ---------- people who move or leave ----------

@pytest.fixture
def moved(shop):
    """The therapist now works somewhere else; their client and history stay theirs."""
    owner, headers = _user("practice_owner")
    web.post("/client/journal", json={"text": "I want to end my life", "shared": True}, headers=shop["client"] | {"Idempotency-Key": f"move-{owner}"})
    with SessionLocal() as db:
        there = Practice(name="Second Practice", slug=f"second-{owner}", owner_id=owner, status="published", verified=True)
        db.add(there)
        db.flush()
        pid = there.id
        db.execute(update(TherapistProfile).where(TherapistProfile.user_id == shop["tid"]).values(practice_id=pid))
        db.commit()
    yield shop | {"new_owner": headers, "there": pid}
    with SessionLocal() as db:
        db.execute(update(TherapistProfile).where(TherapistProfile.user_id == shop["tid"]).values(practice_id=shop["pid"]))
        db.delete(db.get_one(User, owner))
        db.commit()


def test_a_therapist_who_changes_practice_keeps_their_clients(moved) -> None:
    alert = next(a for a in web.get("/therapists/me/alerts", headers=moved["therapist"]).json()["items"] if a["type"] == "risk")
    assert web.post(f"/alerts/{alert['id']}/acknowledge", headers=moved["therapist"]).status_code == 200
    web.post("/client/journal", json={"text": "A calmer week", "shared": True}, headers=moved["client"] | {"Idempotency-Key": f"after-{moved['there']}"})
    web.put("/client/mood", json={"mood": 4, "sleep_hours": 7}, headers=moved["client"])
    web.post("/client/screenings", json={"type": "GAD7", "answers": [1] * 7}, headers=moved["client"])
    cid = moved["cid"]
    assert "calmer" in web.get(f"/clients/{cid}/journal", headers=moved["therapist"]).text
    assert web.get(f"/clients/{cid}/mood-trend", headers=moved["therapist"]).json()["count"] == 1
    assert web.get(f"/clients/{cid}/assessments", headers=moved["therapist"]).json()["items"]
    day = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
    assert web.post("/therapists/me/availability/time-off", json={"first_day": day, "last_day": day}, headers=moved["therapist"]).status_code == 200


def test_history_stays_with_the_practice_where_it_happened(moved) -> None:
    with SessionLocal() as db:
        slot = db.get_one(Booking, moved["booking"]).availability_slot_id
        past = datetime.now(timezone.utc) - timedelta(days=3)
        db.execute(update(AvailabilitySlot).where(AvailabilitySlot.id == slot).values(starts_at=past, ends_at=past + timedelta(minutes=50)))
        db.commit()
    held = lambda who: sum(m["sessions"] for m in web.get("/analytics/practice", headers=who).json()["revenue_per_month"])  # noqa: E731
    assert held(moved["owner"]) == 1 and held(moved["new_owner"]) == 0
    record = web.post("/client/care-record/preview", json={"parts": ["sessions"], "words": ""}, headers=moved["client"]).json()
    assert record["sessions"][0]["practice"] == "Regression Practice"


def test_a_former_team_member_cannot_bill_as_the_practice(shop) -> None:
    with SessionLocal() as db:
        db.execute(update(TherapistProfile).where(TherapistProfile.user_id == shop["tid"]).values(left_practice_at=datetime.now(timezone.utc)))
        db.commit()
    assert bill(shop).status_code == 409


def test_deleting_an_account_is_not_a_way_around_the_late_fee(shop) -> None:
    settings(shop, late_cancel_percent=50, invoice_on_booking=True)
    _reserve(shop, _slot(shop, timedelta(hours=3)))
    link = web.post("/client/care-record/shares", json={"parts": ["mood"], "words": "", "label": "Dr", "days": 7}, headers=shop["client"]).json()
    assert web.post("/account/deletion", json={"password": "secret1234"}, headers=shop["client"]).status_code == 200
    fees = [i["description"] for i in web.get("/client/invoices", headers=shop["client"]).json()["items"]]
    assert "Late cancellation" in fees
    opened = web.post("/care-record/open", json={"token": link["link"].split("token=")[1], "pin": link["pin"]})
    assert opened.status_code == 410  # shared links stop at once


def test_a_therapist_who_is_leaving_takes_nobody_new_and_is_not_erased_with_sessions_waiting(shop) -> None:
    with SessionLocal() as db:
        db.add(AccountDeletion(user_id=shop["tid"], erase_after=datetime.now(timezone.utc) - timedelta(minutes=1)))
        db.commit()
    assert web.get(f"/therapists/public/{shop['profile']}").status_code == 404
    assert web.post("/bookings", json={"availability_slot_id": _slot(shop, timedelta(days=5))}, headers=shop["other"]).status_code == 404
    with SessionLocal() as db:
        assert erase(db, shop["tid"]) is False and db.get_one(User, shop["tid"]).is_active
