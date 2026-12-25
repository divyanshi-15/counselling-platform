"""Company programmes: who pays, and who may learn what."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, func, select, update
from test_regressions import _book, _user, web, world  # noqa: F401

from backend.app.db import SessionLocal
from backend.app.models import AvailabilitySlot, Booking, Invoice, Practice, Programme, ProgrammeMember, User

TODAY = date.today()


def _terms(**changes) -> dict:
    return {"company": "Marigold Textiles", "sessions_each": 1, "people": 50, "price": "1200", "starts_on": (TODAY - timedelta(days=60)).isoformat(),
            "ends_on": (TODAY + timedelta(days=200)).isoformat()} | changes


def _add(world, **changes) -> dict:
    r = web.post(f"/owner/practices/{world['practice']}/programmes", json=_terms(**changes), headers=world["owner"])
    assert r.status_code == 200, r.text
    return r.json()


def _look(world) -> dict:
    return web.get(f"/owner/practices/{world['practice']}/programmes", headers=world["owner"]).json()["items"][0]


@pytest.fixture
def programme(world):
    with SessionLocal() as db:
        db.execute(update(Practice).where(Practice.id == world["practice"]).values(billing={"invoice_on_booking": True, "late_cancel_percent": 50}))
        db.commit()
    return _add(world)


@pytest.fixture
def staff():
    people = [_user("client") for _ in range(6)]
    yield people
    with SessionLocal() as db:
        db.execute(delete(User).where(User.id.in_([p[0] for p in people])))
        db.commit()


def _join(programme, headers):
    return web.post(f"/programmes/{programme['code'].lower()}/join", headers=headers)


def _invoices(world) -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count(Invoice.id)).where(Invoice.practice_id == world["practice"], Invoice.status != "void")) or 0


def _left(world, who="client") -> int:
    return web.get("/client/programmes", headers=world[who]).json()["items"][0]["left"]


def test_the_company_pays_until_the_sessions_run_out(world, programme) -> None:
    assert web.get(f"/programmes/{programme['code']}").json()["company"] == "Marigold Textiles"
    for _ in range(2):
        assert _join(programme, world["client"]).json()["items"][0]["left"] == 1
    first = _book(world).json()["id"]
    assert _left(world) == 0 and _invoices(world) == 0
    _book(world, slot=1)
    assert _invoices(world) == 1  # the second session is the client's own
    web.post(f"/bookings/{first}/cancel", headers=world["client"])
    assert _left(world) == 1 and _look(world)["sessions"] == 0


def test_a_late_cancellation_is_billed_to_the_programme(world, programme) -> None:
    _join(programme, world["client"])
    booking = _book(world).json()["id"]
    soon = datetime.now(timezone.utc) + timedelta(hours=2)
    with SessionLocal() as db:
        slot = db.get_one(AvailabilitySlot, world["slots"][0])
        slot.starts_at, slot.ends_at = soon, soon + timedelta(minutes=50)
        db.commit()
    assert web.get("/client/bookings", headers=world["client"]).json()["items"][0]["late_fee"] == 0
    assert web.post(f"/bookings/{booking}/cancel?accept_fee=true", headers=world["client"]).status_code == 200
    assert _left(world) == 0 and _invoices(world) == 0


def test_nobody_learns_who_joined_and_small_groups_stay_hidden(world, programme, staff) -> None:
    link = web.post(f"/owner/programmes/{programme['id']}/report-link", headers=world["owner"]).json()["link"]
    token = {"token": link.split("token=")[1]}
    for _, headers in staff[:4]:
        _join(programme, headers)
    past = (datetime.now(timezone.utc).replace(day=1) - timedelta(days=5)).replace(hour=6)  # last month: the company only sees finished months
    with SessionLocal() as db:
        for n, (uid, _) in enumerate(staff[:4]):
            slot = AvailabilitySlot(therapist_id=world["profile"], starts_at=past + timedelta(hours=n), ends_at=past + timedelta(hours=n, minutes=50))
            db.add(slot)
            db.flush()
            db.add(Booking(client_id=uid, availability_slot_id=slot.id, status="confirmed", programme_id=programme["id"]))
        db.commit()
    mine, report = _look(world), web.post("/company-report", json=token).json()
    assert mine["joined_at_least"] is None and mine["sessions"] == 4 and mine["months"][0]["amount"] == 4 * 120_000
    assert report["joined_at_least"] is None and report["sessions"] is None and report["months"] == []
    for _, headers in staff[4:]:
        _join(programme, headers)
    assert web.post("/company-report", json=token).json()["joined_at_least"] is None  # joining this month does not show yet
    with SessionLocal() as db:
        db.execute(update(ProgrammeMember).where(ProgrammeMember.programme_id == programme["id"]).values(joined_at=past))
        db.commit()
    report = web.post("/company-report", json=token)
    assert report.json()["joined_at_least"] == 5 and report.json()["months"][0]["sessions"] is None and report.json()["sessions"] == 0  # six joined, four came
    with SessionLocal() as db:
        slot = AvailabilitySlot(therapist_id=world["profile"], starts_at=past + timedelta(hours=9), ends_at=past + timedelta(hours=10))
        db.add(slot)
        db.flush()
        db.add(Booking(client_id=staff[4][0], availability_slot_id=slot.id, status="confirmed", programme_id=programme["id"]))
        db.commit()
    report = web.post("/company-report", json=token)
    assert report.json()["sessions"] == 5
    for text in (report.text, str(_look(world))):
        assert "client" not in text.lower() and "@" not in text
    web.post(f"/owner/programmes/{programme['id']}/report-link", headers=world["owner"])
    assert web.post("/company-report", json=token).status_code == 404  # a new link replaces the old one


def test_who_can_run_and_join_programmes(world, programme) -> None:
    other = _user("practice_owner")
    try:
        url = f"/owner/practices/{world['practice']}/programmes"
        for who in (world["client"], world["therapist"], other[1]):
            assert web.get(url, headers=who).status_code == 403 and web.post(url, json=_terms(), headers=who).status_code == 403
        for action in ("close", "report-link"):
            assert web.post(f"/owner/programmes/{programme['id']}/{action}", headers=other[1]).status_code == 404
            assert web.post(f"/owner/programmes/{programme['id']}/{action}", headers=world["therapist"]).status_code == 403
        assert _join(programme, world["therapist"]).status_code == 403 and _join(programme, None).status_code == 401
        assert web.get("/client/programmes", headers=world["other"]).json() == {"items": []}
        assert web.get("/client/programmes", headers=world["owner"]).status_code == 403
    finally:
        with SessionLocal() as db:
            db.delete(db.get_one(User, other[0]))
            db.commit()


def test_limits_dates_and_closing(world, programme) -> None:
    for bad in ({"people": 4}, {"ends_on": TODAY.isoformat(), "starts_on": TODAY.isoformat()}, {"starts_on": "2020-01-01", "ends_on": "2021-01-01"}, {"sessions_each": 0}):
        assert web.post(f"/owner/practices/{world['practice']}/programmes", json=_terms(**bad), headers=world["owner"]).status_code == 422
    _join(programme, world["client"])
    with SessionLocal() as db:
        db.execute(update(Programme).where(Programme.id == programme["id"]).values(people=1))
        db.commit()
    assert _join(programme, world["other"]).status_code == 409
    assert web.post(f"/owner/programmes/{programme['id']}/close", headers=world["owner"]).json()["open"] is False
    assert _join(programme, world["other"]).status_code == 404 and web.get(f"/programmes/{programme['code']}").status_code == 404
    _book(world)
    assert _invoices(world) == 1  # a closed programme pays for nothing new
    with SessionLocal() as db:
        db.execute(update(Practice).where(Practice.id == world["practice"]).values(verified=False))
        db.commit()
    assert web.post(f"/owner/practices/{world['practice']}/programmes", json=_terms(), headers=world["owner"]).status_code == 409


def test_a_programme_of_another_practice_does_not_pay_here(world, programme) -> None:
    other = _user("practice_owner")
    with SessionLocal() as db:
        elsewhere = Practice(name="Elsewhere", slug=f"elsewhere-{world['practice']}", owner_id=other[0], status="published", verified=True)
        db.add(elsewhere)
        db.flush()
        row = Programme(practice_id=elsewhere.id, company="X", code=f"ELSE{world['practice']}", sessions_each=5, people=5, price=1, starts_on=TODAY, ends_on=TODAY + timedelta(days=90))
        db.add(row)
        db.flush()
        db.add(ProgrammeMember(programme_id=row.id, client_id=world["ids"]["client"]))
        db.commit()
    try:
        _book(world)
        assert _left(world) == 5 and _invoices(world) == 1
    finally:
        with SessionLocal() as db:
            db.delete(db.get_one(User, other[0]))
            db.commit()


def test_the_launch_steps_follow_the_real_state(world) -> None:
    url = f"/owner/practices/{world['practice']}/launchpad"
    steps = {s["key"]: s for s in web.get(url, headers=world["owner"]).json()["steps"]}
    assert steps["verified"]["done"] and steps["published"]["done"] and steps["team"]["done"] and steps["hours"]["done"]
    assert not steps["payments"]["done"] and not steps["clients"]["done"] and not steps["companies"]["done"] and steps["companies"]["optional"]
    _add(world)
    _book(world)
    out = web.get(url, headers=world["owner"]).json()
    assert {s["key"] for s in out["steps"] if s["done"]} == {"profile", "verified", "published", "team", "hours", "clients", "companies"} and (out["done"], out["total"]) == (6, 7)
    for who in (world["client"], world["therapist"]):
        assert web.get(url, headers=who).status_code == 403
