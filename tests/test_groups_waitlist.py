"""Group sessions, their video room, and the waitlist."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, func, select, update
from starlette.websockets import WebSocketDisconnect
from test_calls import needs_redis, until
from test_care_tools import kinds, pair  # noqa: F401
from test_crypto import _dump
from test_practice_money_and_calendar import office, settings  # noqa: F401
from test_regressions import _alerts, _book, _user, web, world  # noqa: F401

from backend.app.calls import _key
from backend.app.db import SessionLocal
from backend.app.models import AvailabilitySlot, Booking, GroupMeeting, GroupMember, OutboxEvent, User, WaitlistEntry
from backend.app.redis_client import get_redis
from backend.app.session_reminders import session_reminders
from backend.app.waitlist import tell_waiting_clients


def _start(days: float = 10) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def _group(office, **changes):
    body = {"title": "Calmer evenings", "description": "Six weeks of small steps for winding down.", "language": "en", "capacity": 2, "fee": "1200", "first_meeting": _start(), "meetings": 3}
    return web.post("/therapists/me/groups", json=body | changes, headers=office["therapist"])


def _join(gid, headers, name="Ashavari", agree=True):
    return web.post(f"/groups/{gid}/join", json={"shown_name": name, "agree": agree}, headers=headers)


@pytest.fixture
def people():
    made = [_user("client") for _ in range(4)]
    yield [h for _, h in made]
    with SessionLocal() as db:
        db.execute(delete(User).where(User.id.in_([i for i, _ in made])))
        db.commit()


def test_joining_pays_once_and_shows_only_a_chosen_name(office, people) -> None:
    group = _group(office).json()
    gid = group["id"]
    assert len(group["meetings"]) == 3 and group["spots_left"] == 2
    assert gid in {g["id"] for g in web.get("/groups").json()["items"]}
    assert _join(gid, people[0], agree=False).status_code == 422
    for _ in range(2):
        joined = _join(gid, people[0]).json()
    assert joined["status"] == "joined"
    assert web.get(f"/invoices/{joined['invoice_id']}", headers=people[0]).json()["total"] == 120000
    roster = web.get(f"/therapists/me/groups/{gid}", headers=office["therapist"]).json()
    assert [(m["shown_name"], m["paid"]) for m in roster["members"]] == [("Ashavari", "due")]
    assert "Ashavari" not in web.get("/groups").text and "members" not in web.get("/client/groups", headers=people[0]).text
    assert _dump("Ashavari") == [] and "group_joined" in kinds(office["therapist"])


def test_the_last_place_goes_to_one_person(office, people) -> None:
    gid = _group(office).json()["id"]
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(r.status_code for r in pool.map(lambda h: _join(gid, h), people))
    assert codes == [200, 200, 409, 409]
    with SessionLocal() as db:
        assert db.scalar(select(func.count(GroupMember.id)).where(GroupMember.group_id == gid)) == 2


def test_a_group_does_not_open_a_members_records(office, people) -> None:
    gid = _group(office).json()["id"]
    _join(gid, people[0])
    with SessionLocal() as db:
        cid = db.scalars(select(GroupMember.client_id).where(GroupMember.group_id == gid)).one()
    assert web.get(f"/clients/{cid}/journal", headers=office["therapist"]).status_code == 403
    assert web.get(f"/messages/{cid}", headers=office["therapist"]).status_code == 403


def test_who_may_see_and_change_a_group(office, people) -> None:
    gid = _group(office).json()["id"]
    member = _join(gid, people[0]).json()
    assert member["status"] == "joined"
    tid, other = _user("therapist")
    try:
        for method, path, body in (("get", "", None), ("put", "/open", {"open": False}), ("post", "/meetings/1/cancel", None), ("post", "/members/1/remove", None)):
            call = lambda h: web.request(method.upper(), f"/therapists/me/groups/{gid}{path}", json=body, headers=h).status_code  # noqa: B023,E731
            assert call(other) == 404 and call(people[0]) == 403 and call(office["owner"]) == 403
    finally:
        with SessionLocal() as db:
            db.execute(delete(User).where(User.id == tid))
            db.commit()
    assert web.post(f"/groups/{gid}/leave", headers=people[1]).status_code == 404
    assert _join(gid, office["owner"]).status_code == 403


def test_leaving_before_it_starts_cancels_the_invoice(office, people) -> None:
    gid = _group(office).json()["id"]
    inv = _join(gid, people[0]).json()["invoice_id"]
    assert web.post(f"/groups/{gid}/leave", headers=people[0]).json()["items"] == []
    assert web.get(f"/invoices/{inv}", headers=people[0]).json()["status"] == "void"
    again = _join(gid, people[0]).json()["invoice_id"]
    assert again != inv
    with SessionLocal() as db:
        first = db.scalars(select(GroupMeeting).where(GroupMeeting.group_id == gid).order_by(GroupMeeting.starts_at).limit(1)).one()
        first.starts_at = datetime.now(timezone.utc) - timedelta(hours=2)
        db.commit()
    assert web.post(f"/groups/{gid}/leave", headers=people[0]).status_code == 409


def test_coming_back_to_a_paid_group_is_not_charged_again(office, people) -> None:
    gid = _group(office).json()["id"]
    inv = _join(gid, people[0]).json()["invoice_id"]
    web.post(f"/invoices/{inv}/confirm", json={"method": "upi"}, headers=office["therapist"])
    assert web.post(f"/groups/{gid}/leave", headers=people[0]).status_code == 200
    back = _join(gid, people[0]).json()
    assert back["status"] == "joined" and back["invoice_id"] == inv
    assert len(web.get("/client/invoices", headers=people[0]).json()["items"]) == 1


def test_the_calendar_keeps_one_thing_at_a_time(office) -> None:
    at = datetime.now(timezone.utc) + timedelta(days=12)
    slot = {"starts_at": at.isoformat(), "ends_at": (at + timedelta(minutes=50)).isoformat()}
    free = web.post("/therapists/me/availability", json=slot, headers=office["therapist"]).json()["id"]
    assert _group(office, first_meeting=at.isoformat(), meetings=1).status_code == 200
    with SessionLocal() as db:
        assert db.get_one(AvailabilitySlot, free).withdrawn_at is not None  # nobody can book over the group
        booked = db.get_one(AvailabilitySlot, db.get_one(Booking, office["booking"]).availability_slot_id).starts_at
    assert web.post("/therapists/me/availability", json=slot, headers=office["therapist"]).status_code == 409
    assert _group(office, first_meeting=booked.isoformat(), meetings=1).status_code == 409
    assert _group(office, first_meeting=at.isoformat()).status_code == 409


def test_what_a_group_may_say(office) -> None:
    assert _group(office, description="We guarantee a cure for anxiety, guaranteed results.").status_code == 422
    assert _group(office, capacity=12).status_code == 422 and _group(office, capacity=12, place="Studio 2, Indiranagar").status_code == 200


def test_a_crisis_in_the_name_field_is_answered(office, people) -> None:
    gid = _group(office).json()["id"]
    out = _join(gid, people[0], name="I want to die").json()
    assert out["status"] == "crisis" and "14416" in out["message"]
    with SessionLocal() as db:
        assert db.scalars(select(GroupMember).where(GroupMember.group_id == gid)).all() == []


def test_a_cancelled_meeting_and_a_reminder(office, people) -> None:
    group = _group(office, first_meeting=_start(0.9), fee="0").json()
    gid, meeting = group["id"], group["meetings"][0]["id"]
    assert _join(gid, people[0]).json()["invoice_id"] is None
    with SessionLocal() as db:
        db.execute(update(GroupMember).where(GroupMember.group_id == gid).values(joined_at=datetime.now(timezone.utc) - timedelta(days=5)))
        db.commit()
        session_reminders(db)
        session_reminders(db)
        assert db.scalar(select(func.count(OutboxEvent.id)).where(OutboxEvent.idempotency_key.like(f"day:group:{meeting}:%"))) == 1
    out = web.post(f"/therapists/me/groups/{gid}/meetings/{meeting}/cancel", headers=office["therapist"]).json()
    assert [m["cancelled"] for m in out["group"]["meetings"]] == [True, False, False] and "group_change" in kinds(people[0])


# ---------- the room ----------

@pytest.fixture
def room(office, people, monkeypatch):
    monkeypatch.setenv("CALL_OPENS_MINUTES_BEFORE", "100000")
    group = _group(office).json()
    redis = get_redis()
    if redis is not None:  # ids start again with each test database, Redis does not
        for what in ("people", "open", "removed"):
            redis.delete(_key(group["meetings"][0]["id"], f"group:{what}"))
    for headers, name in zip(people[:2], ("Ashavari", "Ravi"), strict=True):
        _join(group["id"], headers, name)
        web.post("/client/consents", json={"kind": "online_sessions", "granted": True}, headers=headers)
    return office | {"gid": group["id"], "meeting": group["meetings"][0]["id"], "a": people[0], "b": people[1], "stranger": people[2]}


def _enter(room, who):
    return web.websocket_connect(f"/group-meetings/{room['meeting']}/call", headers=room[who])


def _refused(room, who) -> int:
    with pytest.raises(WebSocketDisconnect) as caught, _enter(room, who) as ws:
        ws.receive_json()
    return caught.value.code


@needs_redis
def test_members_wait_for_the_therapist_then_reach_each_other(room) -> None:
    with _enter(room, "a") as a, _enter(room, "b") as b:
        ida, idb = (until(ws, lambda m: m["type"] == "you")["id"] for ws in (a, b))
        state = until(a, lambda m: m["type"] == "state" and len(m["people"]) == 2)
        assert state["open"] is False and {p["name"] for p in state["people"]} == {"Ashavari", "Ravi"} and set(state["people"][0]) == {"id", "name", "host"}
        a.send_json({"type": "signal", "to": idb, "data": "too early"})
        a.send_json({"type": "end"})  # members cannot run the room
        a.send_json({"type": "remove", "to": idb})
        with _enter(room, "therapist") as host:
            until(b, lambda m: m["type"] != "state" or m["open"])
            until(a, lambda m: m["type"] == "state" and m["open"])
            a.send_json({"type": "signal", "to": idb, "data": "hello"})
            assert until(b, lambda m: m["type"] == "signal") == {"type": "signal", "from": ida, "data": "hello"}
            host.close()  # the therapist's connection drops: the others wait again
            until(a, lambda m: m["type"] == "state" and not m["open"])
        with _enter(room, "therapist") as host:
            until(a, lambda m: m["type"] == "state" and m["open"])
            host.send_json({"type": "remove", "to": idb})
            until(b, lambda m: m["type"] == "removed")
            assert _refused(room, "b") == 4403  # and cannot come straight back
            host.send_json({"type": "end"})
            until(a, lambda m: m["type"] == "ended")


@needs_redis
def test_who_may_enter_the_room(room, monkeypatch) -> None:
    path = f"/group-meetings/{room['meeting']}/call"
    assert _refused(room, "stranger") == 4403 and _refused(room, "client") == 4403
    assert web.get(path, headers=room["stranger"]).status_code == 404 and web.get(path, headers=room["owner"]).status_code == 403
    web.post("/client/consents", json={"kind": "online_sessions", "granted": False}, headers=room["a"])
    assert _refused(room, "a") == 4428 and web.get(path, headers=room["a"]).json()["needs_consent"] is True
    monkeypatch.setenv("CALL_OPENS_MINUTES_BEFORE", "15")
    assert _refused(room, "b") == 4425


# ---------- waitlist ----------

def _wait(office, headers, **body):
    return web.put(f"/therapists/{office['profile']}/waitlist", json={"days": [], "parts": []} | body, headers=headers)


def _tell() -> None:
    with SessionLocal() as db:
        tell_waiting_clients(db)


def test_waiting_clients_hear_once_about_a_time_that_suits_them(world, people) -> None:
    from backend.app.schedule import IST

    any_time, wrong_part = people[0], people[1]
    assert _wait(world, any_time).json()["waiting"] is True
    at = (datetime.now(IST) + timedelta(days=9)).replace(hour=10, minute=0, second=0, microsecond=0)
    _wait(world, wrong_part, days=[at.weekday()], parts=["evening"])
    _tell()
    assert "slot_open" not in kinds(any_time)  # what was already on the page is not news
    web.post("/therapists/me/availability", json={"starts_at": at.isoformat(), "ends_at": (at + timedelta(minutes=50)).isoformat()}, headers=world["therapist"])
    _tell()
    _tell()
    assert kinds(any_time).count("slot_open") == 1 and "slot_open" not in kinds(wrong_part)
    waiting = web.get("/therapists/me/waitlist", headers=world["therapist"]).json()["items"]
    assert len(waiting) == 2 and "client_id" not in waiting[0] and "email" not in waiting[0]


def test_a_cancelled_session_reaches_the_waitlist_and_booking_ends_the_wait(world, people) -> None:
    booking = _book(world).json()["id"]
    _wait(world, people[0])
    web.post(f"/bookings/{booking}/cancel", headers=world["client"])
    _tell()
    assert "slot_open" in kinds(people[0])
    assert web.post("/bookings", json={"availability_slot_id": world["slots"][0]}, headers=people[0]).status_code == 200
    assert web.get(f"/therapists/{world['profile']}/waitlist", headers=people[0]).json()["waiting"] is False


def test_the_waitlist_is_each_clients_own(world, people) -> None:
    _wait(world, people[0], days=[1])
    assert _wait(world, people[0], days=[9]).status_code == 422
    assert web.get(f"/therapists/{world['profile']}/waitlist", headers=people[1]).json()["waiting"] is False
    web.delete(f"/therapists/{world['profile']}/waitlist", headers=people[1])
    with SessionLocal() as db:
        assert db.scalar(select(func.count(WaitlistEntry.id)).where(WaitlistEntry.days.is_not(None))) >= 1
    assert web.delete(f"/therapists/{world['profile']}/waitlist", headers=people[0]).json()["waiting"] is False
    assert web.get("/therapists/me/waitlist", headers=people[0]).status_code == 403
