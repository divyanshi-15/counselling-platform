"""What the client says around a session, and the care record they can take with them."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update
from test_care_tools import kinds, pair  # noqa: F401
from test_crypto import _dump
from test_regressions import _alerts, _book, web, world  # noqa: F401

from backend.app.care_record import delete_expired
from backend.app.db import SessionLocal
from backend.app.models import AvailabilitySlot, Booking, CareShare

CRISIS = "I want to end my life"


def _move(booking: int, days: float) -> None:
    at = datetime.now(timezone.utc) + timedelta(days=days)
    with SessionLocal() as db:
        slot = db.get_one(Booking, booking).availability_slot_id
        db.execute(update(AvailabilitySlot).where(AvailabilitySlot.id == slot).values(starts_at=at, ends_at=at + timedelta(minutes=50)))
        db.commit()


def _agenda(pair, text, who="client"):
    return web.put(f"/client/bookings/{pair['booking']}/agenda", json={"text": text}, headers=pair[who])


def _rate(pair, ratings, comment="", booking=None, who="client"):
    return web.put(f"/client/bookings/{booking or pair['booking']}/feedback", json={"ratings": ratings, "comment": comment}, headers=pair[who])


def _seen(pair) -> list[dict]:
    return web.get(f"/clients/{pair['cid']}/session-checks", headers=pair["therapist"]).json()["items"]


# ---------- before and after a session ----------

def test_the_therapist_reads_what_the_client_wants_from_the_session(pair) -> None:
    assert _agenda(pair, "My sisterunique's wedding").json()["status"] == "saved"
    assert _seen(pair)[0]["agenda"] == "My sisterunique's wedding" and "session_agenda" in kinds(pair["therapist"]) and _dump("sisterunique") == []
    mine = web.get(f"/client/bookings/{pair['booking']}/check", headers=pair["client"]).json()
    assert mine["can_write"] and not mine["can_rate"] and mine["agenda"].startswith("My sister")
    _agenda(pair, "  ")
    assert _seen(pair)[0]["agenda"] == ""
    assert _rate(pair, [5, 5, 5, 5]).status_code == 409  # not before it happened
    _move(pair["booking"], -1)
    assert _agenda(pair, "too late").status_code == 409
    _move(pair["booking"], -40)
    assert _rate(pair, [5, 5, 5, 5]).status_code == 409


def test_a_fall_in_the_ratings_is_pointed_out(pair) -> None:
    second = _book(pair, slot=1).json()["id"]
    _move(pair["booking"], -8)
    _move(second, -1)
    _rate(pair, [5, 5, 4, 5], "Good")
    assert _seen(pair)[0]["flag"] is None and "session_feedback" in kinds(pair["therapist"])
    _rate(pair, [4, 3, 4, 3], booking=second)
    latest, first = _seen(pair)
    assert latest["flag"] == "drop" and latest["average"] == 3.5 and first["flag"] is None and first["comment"] == "Good"
    _rate(pair, [5, 5, 2, 5], booking=second)
    assert _seen(pair)[0]["flag"] == "low"
    for bad in ([5, 5, 5], [6, 5, 5, 5], [0, 1, 1, 1]):
        assert _rate(pair, bad).status_code == 422


def test_a_crisis_is_answered_even_when_nothing_can_be_saved(pair) -> None:
    out = _agenda(pair, CRISIS).json()
    assert out["status"] == "crisis" and "14416" in out["message"] and _alerts(pair["cid"]) == 1 and _seen(pair) == []
    assert _rate(pair, [1, 1, 1, 1], CRISIS).json()["status"] == "crisis" and _alerts(pair["cid"]) == 2


def test_who_can_read_and_write_session_checks(pair) -> None:
    for who in ("other", "therapist", "owner", "stranger"):
        refused = (403, 404)  # with row-level security the booking does not even exist for them
        assert _agenda(pair, "x", who).status_code in refused and _rate(pair, [1, 1, 1, 1], who=who).status_code in refused
        assert web.get(f"/client/bookings/{pair['booking']}/check", headers=pair[who]).status_code in refused
    for who in ("other", "client", "owner", "stranger"):
        assert web.get(f"/clients/{pair['cid']}/session-checks", headers=pair[who]).status_code == 403


# ---------- the care record ----------

URL = "/client/care-record/shares"


def _share(pair, **changes) -> dict:
    r = web.post(URL, json={"label": "Dr Newperson", "parts": ["sessions", "scores", "mood", "exercises"], "words": "unusualword matters to me", "days": 7} | changes, headers=pair["client"])
    assert r.status_code == 200, r.text
    return r.json()


def _open(made: dict, pin: str | None = None):
    return web.post("/care-record/open", json={"token": made["link"].split("token=")[1], "pin": pin or made["pin"]})


@pytest.fixture
def cared_for(pair):
    _move(pair["booking"], -3)
    web.put(f"/bookings/{pair['booking']}/session-notes", json={"raw_notes": "Secretnote about the client", "source": "typed"}, headers=pair["therapist"])
    web.post(f"/clients/{pair['cid']}/case-plans", json={"approach": "CBT", "formulation_text": "Secretplan", "goals": []}, headers=pair["therapist"])
    web.post("/client/screenings", json={"type": "GAD7", "answers": [1] * 7}, headers=pair["client"])
    web.put("/client/mood", json={"mood": 4, "sleep_hours": 7, "note": "Secretmood"}, headers=pair["client"])
    web.post(f"/clients/{pair['cid']}/homework", json={"title": "Walk after lunch"}, headers=pair["therapist"])
    return pair


def test_the_other_person_sees_what_was_chosen_and_nothing_a_therapist_wrote(cared_for) -> None:
    made = _share(cared_for)
    opened = _open(made)
    out = opened.json()
    assert out["sessions"][0] | {"first": 0, "last": 0} == {"therapist": "Therapist", "practice": "Regression Practice", "sessions": 1, "first": 0, "last": 0}
    assert (out["scores"][0]["name"], out["scores"][0]["total"], out["scores"][0]["highest"]) == ("GAD-7", 7, 21)
    assert out["mood"]["mood"] == 4 and out["exercises"] == [{"title": "Walk after lunch", "done": False}] and "unusualword" in out["words"]
    assert "Secret" not in opened.text and "@" not in opened.text and _dump("unusualword") == [] and _dump("Newperson") == []
    some = _open(_share(cared_for, parts=["scores"], words="")).json()
    assert some["scores"] and some["sessions"] is None and some["mood"] is None and some["exercises"] is None
    listed = web.get(URL, headers=cared_for["client"]).json()["items"]
    assert listed[1]["opened"] == 1 and listed[1]["last_opened_at"] and "record_opened" in kinds(cared_for["client"])
    assert made["pin"] not in str(listed)
    web.put("/client/mood", json={"mood": 1, "sleep_hours": 7}, headers=cared_for["client"])
    assert _open(made).json()["mood"]["mood"] == 4  # a copy: later entries do not reach it


def test_a_wrong_pin_locks_the_link_and_stopping_or_expiry_ends_it(pair) -> None:
    made = _share(pair)
    wrong = "000000" if made["pin"] != "000000" else "111111"
    assert [_open(made, wrong).status_code for _ in range(5)] == [403] * 5
    assert _open(made).status_code == 410 and web.get(URL, headers=pair["client"]).json()["items"][0]["locked"] is True
    made = _share(pair)
    rid = web.get(URL, headers=pair["client"]).json()["items"][0]["id"]
    assert web.delete(f"{URL}/{rid}", headers=pair["other"]).status_code == 404 and _open(made).status_code == 200
    web.delete(f"{URL}/{rid}", headers=pair["client"])
    assert _open(made).status_code == 410
    made = _share(pair)
    with SessionLocal() as db:
        db.execute(update(CareShare).where(CareShare.client_id == pair["cid"]).values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
        db.commit()
        assert _open(made).status_code == 410
        assert delete_expired(db) >= 1 and db.scalar(select(CareShare.id).where(CareShare.client_id == pair["cid"])) is None


def test_only_the_client_makes_a_care_record_and_a_crisis_stops_it(pair) -> None:
    for who in ("therapist", "owner", "stranger"):
        assert web.post(URL, json={"label": "x", "parts": ["scores"]}, headers=pair[who]).status_code == 403
        assert web.post("/client/care-record/preview", json={"parts": ["scores"]}, headers=pair[who]).status_code == 403
        assert web.get(URL, headers=pair[who]).status_code == 403
    assert web.get(URL, headers=pair["other"]).json() == {"items": []}
    assert web.post(URL, json={"label": "x"}, headers=pair["client"]).status_code == 422
    out = _share(pair, words=CRISIS)
    assert out["status"] == "crisis" and "14416" in out["message"] and out["link"] is None and _alerts(pair["cid"]) == 1
    assert web.get(URL, headers=pair["client"]).json() == {"items": []}
