"""Invoices, payment confirmation, weekly hours, time off, calendar files: the arithmetic, the states, and who may do what."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select
from test_care_tools import kinds, pair  # noqa: F401
from test_crypto import _dump
from test_regressions import _book, web, world  # noqa: F401

from backend.app.db import SessionLocal
from backend.app.models import Practice, TherapistProfile

DETAILS = {"legal_name": "Calm Minds LLP", "address": "Indiranagar, Bengaluru", "upi_id": "calmminds@sample", "gstin": "", "tax_percent": "0", "invoice_on_booking": False}
GSTIN = "29ABCDE1234F1Z5"


@pytest.fixture
def office(pair):  # noqa: F811
    """The pair, with the id of their practice and a fee."""
    with SessionLocal() as db:
        profile = db.scalars(select(TherapistProfile).where(TherapistProfile.user_id == pair["tid"])).one()
        profile.fee = 1500
        practice = db.get_one(Practice, profile.practice_id)
        pid = practice.id
        db.commit()
    return pair | {"pid": pid}


def bill(office, amount="1500", key=None, headers=None):
    return web.post(f"/clients/{office['cid']}/invoices", json={"amount": amount, "description": "Couples intake session", "key": key or uuid4().hex},
                    headers=headers or office["therapist"])


def settings(office, headers=None, **changes):
    return web.put(f"/owner/practices/{office['pid']}/billing", json=DETAILS | changes, headers=headers or office["owner"])


def test_from_invoice_to_receipt(office) -> None:
    assert settings(office, gstin=GSTIN, tax_percent="18").status_code == 200
    inv = bill(office, "1499.50").json()
    assert (inv["subtotal"], inv["tax"], inv["total"]) == (149950, 26991, 176941) and inv["issuer"] == {"name": "Calm Minds LLP", "address": "Indiranagar, Bengaluru", "gstin": GSTIN}
    url = f"/invoices/{inv['id']}"
    seen = web.get(url, headers=office["client"]).json()
    assert seen["upi_link"].startswith("upi://pay?pa=calmminds@sample&") and "am=1769.41" in seen["upi_link"] and "Couples" not in seen["upi_link"]
    assert "invoice" in kinds(office["client"])
    assert web.post(f"{url}/paid", json={"reference": "please call me"}, headers=office["client"]).status_code == 422  # a number, never a message
    said = web.post(f"{url}/paid", json={"reference": "UTR123456789"}, headers=office["client"]).json()
    assert said["status"] == "reported" and said["paid_at"] is None  # the client's word is not proof
    assert "payment_reported" in kinds(office["therapist"])
    for _ in range(2):  # confirming twice is harmless
        done = web.post(f"{url}/confirm", json={"method": "upi"}, headers=office["therapist"]).json()
    assert done["status"] == "paid" and done["reference"] == "UTR123456789" and done["upi_link"] is None
    assert web.post(f"{url}/void", headers=office["therapist"]).status_code == 409
    assert web.post(f"{url}/paid", json={"reference": "UTR1234"}, headers=office["client"]).status_code == 409
    settings(office, legal_name="New Name")
    assert web.get(url, headers=office["client"]).json()["issuer"]["name"] == "Calm Minds LLP"  # an old invoice does not change
    assert _dump("Couples intake session") == [] and "Couples intake session" in web.get("/client/export", headers=office["client"]).text


def test_the_owner_sees_money_but_not_clients(office) -> None:
    settings(office)
    a, b = bill(office, "100").json(), bill(office, "250").json()
    web.post(f"/invoices/{a['id']}/confirm", json={"method": "cash"}, headers=office["therapist"])
    out = web.get(f"/owner/practices/{office['pid']}/invoices", headers=office["owner"])
    assert out.json()["received_this_month"] == 10000 and out.json()["outstanding"] == 25000
    assert {i["number"] for i in out.json()["items"]} == {a["number"], b["number"]}
    assert "Couples" not in out.text and "client" not in out.text and a["client"] not in out.text


def test_numbers_have_no_gaps_and_a_retry_does_not_bill_twice(office) -> None:
    key = uuid4().hex
    with ThreadPoolExecutor(6) as pool:
        numbers = [r.json()["number"] for r in pool.map(lambda k: bill(office, key=k), [key, key, uuid4().hex, uuid4().hex, uuid4().hex, key])]
    assert sorted(int(n.split("-")[1]) for n in set(numbers)) == [1, 2, 3, 4]


def test_booking_can_send_the_invoice_and_cancelling_takes_it_back(office) -> None:
    settings(office, invoice_on_booking=True)
    web.post(f"/bookings/{office['booking']}/cancel", headers=office["client"])  # booked before invoices were switched on
    booking = _book(office).json()["id"]
    [inv] = web.get("/client/invoices", headers=office["client"]).json()["items"]
    assert inv["total"] == 150000 and inv["description"] == "Session"
    web.post(f"/bookings/{booking}/cancel", headers=office["client"])
    assert web.get("/client/invoices", headers=office["client"]).json()["items"] == []
    assert web.get("/therapists/me/invoices", headers=office["therapist"]).json()["items"][0]["status"] == "void"


@pytest.mark.parametrize("bad", [{"upi_id": "not an id"}, {"upi_id": "a@b&am=1"}, {"gstin": "123"}, {"tax_percent": "18"}, {"tax_percent": "40", "gstin": GSTIN}])
def test_wrong_payment_details_are_refused(office, bad) -> None:
    assert settings(office, **bad).status_code == 422


def test_outsiders_cannot_touch_the_money(office) -> None:
    inv = bill(office).json()["id"]
    for who in ("stranger", "other", "owner"):
        h = office[who]
        assert bill(office, headers=h).status_code == 403
        assert web.get(f"/invoices/{inv}", headers=h).status_code in (403, 404)
        assert web.post(f"/invoices/{inv}/confirm", json={"method": "upi"}, headers=h).status_code in (403, 404)
        assert web.post(f"/invoices/{inv}/void", headers=h).status_code in (403, 404)
        assert web.post(f"/invoices/{inv}/paid", json={"reference": "UTR12345"}, headers=h).status_code in (403, 404)
    assert web.post(f"/invoices/{inv}/confirm", json={"method": "upi"}, headers=office["client"]).status_code == 403
    for h in (office["therapist"], office["client"]):
        assert settings(office, headers=h).status_code == 403
        assert web.get(f"/owner/practices/{office['pid']}/invoices", headers=h).status_code == 403


def test_another_owner_cannot_see_or_change_a_practice(office) -> None:
    from test_regressions import _user
    h = _user("practice_owner")[1]
    assert settings(office, headers=h).status_code == 403
    assert web.get(f"/owner/practices/{office['pid']}/billing", headers=h).status_code == 403
    assert web.get(f"/owner/practices/{office['pid']}/invoices", headers=h).status_code == 403


# ---------- calendar ----------

WEEK = {"days": [0, 2], "start": "10:00", "end": "13:00", "length_minutes": 50, "gap_minutes": 10, "weeks": 2}


def test_weekly_hours_fill_the_calendar_without_overlaps(office) -> None:
    url = "/therapists/me/availability"
    before = {i["id"] for i in web.get(url, headers=office["therapist"]).json()["items"]}
    out = web.post(f"{url}/weekly", json=WEEK, headers=office["therapist"]).json()
    assert 9 <= out["added"] + out["skipped"] <= 12  # two weeks, two days, three sessions; today may be partly over
    new = [i for i in web.get(url, headers=office["therapist"]).json()["items"] if i["id"] not in before]
    ist = [datetime.fromisoformat(i["starts_at"]).astimezone(timezone(timedelta(hours=5, minutes=30))) for i in new]
    assert {t.weekday() for t in ist} == {0, 2} and {t.strftime("%H:%M") for t in ist} == {"10:00", "11:00", "12:00"}
    again = web.post(f"{url}/weekly", json=WEEK | {"start": "10:30"}, headers=office["therapist"]).json()
    assert again["added"] == 0  # every one of these overlaps
    for bad in ({"days": [7]}, {"days": []}, {"end": "10:20"}, {"weeks": 40}):
        assert web.post(f"{url}/weekly", json=WEEK | bad, headers=office["therapist"]).status_code == 422
    assert web.post(f"{url}/weekly", json=WEEK, headers=office["client"]).status_code == 403


def test_time_off_keeps_booked_sessions(office) -> None:
    url, day = "/therapists/me/availability", datetime.now(timezone.utc).date()
    web.post(f"{url}/weekly", json=WEEK | {"days": list(range(7))}, headers=office["therapist"])
    out = web.post(f"{url}/time-off", json={"first_day": day.isoformat(), "last_day": (day + timedelta(days=60)).isoformat()}, headers=office["therapist"]).json()
    assert out["removed"] >= 36 and out["booked"] == 1
    assert [i["booked"] for i in web.get(url, headers=office["therapist"]).json()["items"]] == [True]
    assert web.post(f"{url}/time-off", json={"first_day": "2027-02-02", "last_day": "2027-02-01"}, headers=office["therapist"]).status_code == 422
    assert web.post(f"{url}/weekly", json=WEEK | {"days": list(range(7))}, headers=office["therapist"]).json() == {"added": 0, "skipped": 0, "days_off": 14}  # a holiday is not forgotten
    (off,) = web.get(f"{url}/time-off", headers=office["therapist"]).json()["items"]
    assert web.delete(f"{url}/time-off/{off['id']}", headers=office["client"]).status_code == 403
    assert web.delete(f"{url}/time-off/{off['id']}", headers=office["therapist"]).json()["items"] == []
    assert web.post(f"{url}/weekly", json=WEEK | {"days": list(range(7))}, headers=office["therapist"]).json()["added"] >= 36  # back from leave


def test_session_list_and_calendar_file(office) -> None:
    [mine] = web.get("/client/bookings", headers=office["client"]).json()["items"]
    assert mine["id"] == office["booking"] and mine["therapist"] and mine["past"] is False
    assert web.get("/client/bookings", headers=office["other"]).json()["items"] == []
    ics = web.get(f"/bookings/{mine['id']}/calendar", headers=office["client"])
    assert ics.headers["content-type"].startswith("text/calendar") and "BEGIN:VEVENT\r\n" in ics.text and mine["therapist"] not in ics.text and "ounsel" not in ics.text
    assert web.get(f"/bookings/{mine['id']}/calendar", headers=office["other"]).status_code in (403, 404)
    assert web.get(f"/bookings/{mine['id']}/calendar", headers=office["stranger"]).status_code in (403, 404)
