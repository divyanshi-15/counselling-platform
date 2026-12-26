"""Billing a company: finished months, never a small group, and nobody else's invoice."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select, update
from test_programmes import _add, _look, programme, staff  # noqa: F401
from test_regressions import _user, web, world  # noqa: F401

from backend.app.db import SessionLocal
from backend.app.models import AvailabilitySlot, Booking, Notification, Practice, Programme, User
from backend.app.programmes import Period, periods


def _month(back: int) -> datetime:
    day = datetime.now(timezone.utc).replace(day=10, hour=6, minute=0, second=0, microsecond=0)
    for _ in range(back):
        day = (day.replace(day=1) - timedelta(days=3)).replace(day=10)
    return day


def _came(world, programme, people, back: int) -> None:
    with SessionLocal() as db:
        for n, (uid, _) in enumerate(people):
            at = _month(back) + timedelta(hours=n)
            slot = AvailabilitySlot(therapist_id=world["profile"], starts_at=at, ends_at=at + timedelta(minutes=50))
            db.add(slot)
            db.flush()
            db.add(Booking(client_id=uid, availability_slot_id=slot.id, status="confirmed", programme_id=programme["id"]))
        db.commit()


def _bills(world, programme) -> dict:
    r = web.get(f"/owner/programmes/{programme['id']}/invoices", headers=world["owner"])
    assert r.status_code == 200, r.text
    return r.json()


def _bill(world, programme, **body):
    return web.post(f"/owner/programmes/{programme['id']}/invoices", json=body, headers=world["owner"])


def _token(bills) -> dict:
    return {"token": bills["items"][0]["link"].split("token=")[1]}


def test_small_months_are_put_together() -> None:
    visits = [("2027-01", 1, 2), ("2027-01", 2, 1), ("2027-02", 1, 1), ("2027-02", 3, 1), ("2027-02", 4, 1), ("2027-02", 5, 1), ("2027-03", 1, 4)]
    assert periods(visits) == ([Period("2027-01", "2027-02", 7)], Period("2027-03", "2027-03", 4))
    assert periods([]) == ([], None)


def test_from_the_first_invoice_to_the_money(world, programme, staff) -> None:
    with SessionLocal() as db:
        db.execute(update(Practice).where(Practice.id == world["practice"]).values(billing={"tax_percent": "18", "upi_id": "practice@bank", "bank_details": "Account 0001"}))
        db.commit()
    _came(world, programme, staff[:3], 3)
    held = _bills(world, programme)
    assert held["ready"] is None and held["held"] == 3 and _bill(world, programme).status_code == 409
    _came(world, programme, staff[2:5], 2)
    _came(world, programme, staff[:2], 1)
    ready = _bills(world, programme)
    assert (ready["ready"]["sessions"], ready["ready"]["amount"], ready["held"]) == (6, 6 * 120_000, 2)
    assert _bill(world, programme, gstin="wrong").status_code == 422
    made = _bill(world, programme, address="1 Mill Road").json()
    assert made["ready"] is None and made["items"][0]["total"] == 849_600 and made["address"] == "1 Mill Road"
    assert _bill(world, programme).status_code == 409  # a second click bills nothing twice

    seen = web.post("/company-invoice", json=_token(made))
    page = seen.json()
    assert (page["status"], page["total"], page["tax"], page["bank_details"]) == ("due", 849_600, 129_600, "Account 0001") and "am=8496.00" in page["upi_link"]
    assert "client" not in seen.text.lower()
    said = web.post("/company-invoice/paid", json=_token(made) | {"reference": "UTR12345"}).json()
    assert said["status"] == "reported" and said["bank_details"] is None
    with SessionLocal() as db:
        assert db.scalar(select(Notification.kind).where(Notification.user_id == world["ids"]["owner"], Notification.kind == "company_paid"))
    invoice = made["items"][0]["id"]
    assert web.post(f"/owner/programme-invoices/{invoice}/cancel", headers=world["owner"]).status_code == 409  # money may be on its way
    paid = web.post(f"/owner/programme-invoices/{invoice}/paid", json={"method": "bank"}, headers=world["owner"]).json()["items"][0]
    assert (paid["status"], paid["reference"]) == ("paid", "UTR12345")
    assert web.post("/company-invoice/paid", json=_token(made) | {"reference": "UTR9999"}).status_code == 409


def test_what_is_left_is_billed_when_the_programme_is_over(world, programme, staff) -> None:
    _came(world, programme, staff[:2], 1)
    assert _bills(world, programme)["ready"] is None
    web.post(f"/owner/programmes/{programme['id']}/close", headers=world["owner"])
    assert _bills(world, programme)["ready"]["sessions"] == 2
    _came(world, programme, staff[2:3], 0)  # one session is still to come or just happened
    assert _bills(world, programme)["ready"] is None


def test_a_cancelled_invoice_frees_its_months_but_only_the_newest(world, programme, staff) -> None:
    _came(world, programme, staff[:5], 2)
    first = _bill(world, programme).json()["items"][0]["id"]
    _came(world, programme, staff[:5], 1)
    second = _bill(world, programme).json()["items"][0]
    assert second["sessions"] == 5
    cancel = lambda n: web.post(f"/owner/programme-invoices/{n}/cancel", headers=world["owner"])  # noqa: E731
    assert cancel(first).status_code == 409
    assert cancel(second["id"]).json()["ready"]["sessions"] == 5
    assert cancel(first).json()["ready"]["sessions"] == 10
    again = _bill(world, programme).json()["items"]
    assert again[0]["sessions"] == 10 and len({i["number"] for i in again}) == 3


def test_nobody_else_can_see_or_change_an_invoice(world, programme, staff) -> None:
    _came(world, programme, staff[:5], 1)
    invoice = _bill(world, programme).json()["items"][0]["id"]
    other = _user("practice_owner")
    try:
        for headers, code in ((world["client"], 403), (world["therapist"], 403), (other[1], 404)):
            assert web.get(f"/owner/programmes/{programme['id']}/invoices", headers=headers).status_code == code
            assert web.post(f"/owner/programmes/{programme['id']}/invoices", json={}, headers=headers).status_code == code
            assert web.post(f"/owner/programme-invoices/{invoice}/paid", json={"method": "cash"}, headers=headers).status_code == code
            assert web.post(f"/owner/programme-invoices/{invoice}/cancel", headers=headers).status_code == code
        assert web.post("/company-invoice", json={"token": "x" * 43}).status_code == 404
    finally:
        with SessionLocal() as db:
            db.execute(delete(User).where(User.id == other[0]))
            db.commit()


@pytest.mark.parametrize("price", [0])
def test_a_free_programme_is_never_billed(world, programme, staff, price) -> None:
    with SessionLocal() as db:
        db.execute(update(Programme).where(Programme.id == programme["id"]).values(price=price))
        db.commit()
    _came(world, programme, staff[:5], 1)
    assert _bills(world, programme)["ready"] is None and _bill(world, programme).status_code == 409
