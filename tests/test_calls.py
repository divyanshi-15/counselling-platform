"""Video sessions: who may join, the waiting room, and what the server passes between the two browsers."""
from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select, update
from starlette.websockets import WebSocketDisconnect
from test_regressions import _book, _user, web, world  # noqa: F401

from backend.app.calls import ice_servers
from backend.app.db import SessionLocal
from backend.app.models import AvailabilitySlot, CallSession, ConsentRecord, User
from backend.app.redis_client import redis_status

needs_redis = pytest.mark.skipif(redis_status() != "ok", reason="needs Redis")


def agree(world, who="client") -> None:
    assert web.post("/client/consents", json={"kind": "online_sessions", "granted": True}, headers=world[who]).status_code == 200


@pytest.fixture
def booking(world, monkeypatch) -> int:
    monkeypatch.setenv("CALL_OPENS_MINUTES_BEFORE", "100000")
    agree(world)
    return _book(world).json()["id"]


def join(booking: int, headers: dict[str, str]):
    return web.websocket_connect(f"/bookings/{booking}/call", headers=headers)


def until(ws, want) -> dict:
    """Read messages until one matches."""
    for _ in range(20):
        message = ws.receive_json()
        if want(message):
            return message
    raise AssertionError("message never arrived")


def denied(booking: int, headers: dict[str, str]) -> int:
    with pytest.raises(WebSocketDisconnect) as caught, join(booking, headers) as ws:
        ws.receive_json()
    return caught.value.code


@needs_redis
def test_the_client_waits_until_admitted_and_only_then_are_offers_passed_on(world, booking) -> None:
    with join(booking, world["client"]) as client, join(booking, world["therapist"]) as therapist:
        both = until(therapist, lambda m: m["type"] == "state" and m["client"])
        assert both["admitted"] is False
        client.send_json({"type": "admit"})  # a client cannot let themselves in
        client.send_json({"type": "signal", "data": "too early"})
        therapist.send_json({"type": "signal", "data": "also too early"})
        therapist.send_json({"type": "admit"})
        assert until(client, lambda m: m["type"] != "state" or m["admitted"])["type"] == "state"
        until(therapist, lambda m: m["type"] == "state" and m["admitted"])
        therapist.send_json({"type": "signal", "data": {"sdp": "offer"}})
        assert until(client, lambda m: m["type"] == "signal")["data"] == {"sdp": "offer"}
        client.send_json({"type": "signal", "data": {"sdp": "answer"}})
        assert until(therapist, lambda m: m["type"] == "signal")["data"] == {"sdp": "answer"}
        therapist.send_json({"type": "end"})
        until(client, lambda m: m["type"] == "ended")
    with SessionLocal() as db:
        row = db.scalar(select(CallSession).where(CallSession.booking_id == booking))
        assert row.client_joined_at and row.therapist_joined_at and row.started_at and row.ended_at
        assert row.practice_id == world["practice"]


@needs_redis
def test_a_second_tab_takes_over_from_the_first(world, booking) -> None:
    with join(booking, world["therapist"]) as first:
        until(first, lambda m: m["type"] == "state")
        with join(booking, world["therapist"]) as second:
            until(first, lambda m: m["type"] == "replaced")
            assert until(second, lambda m: m["type"] == "state")["therapist"]


def test_only_the_two_people_in_the_booking_may_join(world, booking, monkeypatch) -> None:
    agree(world, "other")
    assert denied(booking, world["other"]) == 4403
    assert denied(booking, _user("therapist")[1]) == 4403
    assert denied(booking, world["owner"]) == 4403
    assert denied(booking, {}) == 4401
    assert denied(booking, world["therapist"] | {"Origin": "https://evil.example"}) == 4403
    for who in ("other", "owner"):
        assert web.get(f"/bookings/{booking}/call", headers=world[who]).status_code in (403, 404)  # 404 when row-level security hides it first
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == world["ids"]["therapist"]).values(token_version=1))
        db.commit()
    assert denied(booking, world["therapist"]) == 4401  # signed out everywhere


def test_the_room_opens_shortly_before_and_not_after_a_cancellation(world, booking, monkeypatch) -> None:
    monkeypatch.setenv("CALL_OPENS_MINUTES_BEFORE", "15")
    info = web.get(f"/bookings/{booking}/call", headers=world["client"]).json()
    assert info["is_open"] is False and info["other_name"] == "Therapist"
    assert denied(booking, world["client"]) == 4425
    monkeypatch.setenv("CALL_OPENS_MINUTES_BEFORE", "100000")
    web.post(f"/bookings/{booking}/cancel", headers=world["therapist"])
    assert denied(booking, world["client"]) == 4403


def test_a_client_agrees_to_online_sessions_first_and_can_change_their_mind(world, monkeypatch) -> None:
    monkeypatch.setenv("CALL_OPENS_MINUTES_BEFORE", "100000")
    booking = _book(world).json()["id"]
    assert web.get(f"/bookings/{booking}/call", headers=world["client"]).json()["needs_consent"] is True
    assert denied(booking, world["client"]) == 4428
    agree(world), agree(world)
    web.post("/client/consents", json={"kind": "online_sessions", "granted": False}, headers=world["client"])
    assert denied(booking, world["client"]) == 4428
    with SessionLocal() as db:  # every decision is kept; repeating one adds nothing
        assert db.scalars(select(ConsentRecord.granted).where(ConsentRecord.user_id == world["ids"]["client"]).order_by(ConsentRecord.id)).all() == [True, False]
    assert web.get("/client/consents", headers=world["therapist"]).status_code == 403


def test_relay_logins_are_temporary(monkeypatch) -> None:
    monkeypatch.setenv("TURN_URLS", "turn:relay.example:3478")
    monkeypatch.setenv("TURN_SECRET", "s3cret-relay")
    [server] = ice_servers(7)
    assert server.username.endswith(":7") and server.credential and "s3cret" not in server.model_dump_json()
    monkeypatch.setenv("TURN_SECRET", "")
    assert ice_servers(7) == []


def test_two_people_joining_at_the_same_moment_share_one_record(world, booking) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timezone

    from backend.app.calls import _mark

    now = datetime.now(timezone.utc)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: _mark(booking, **{("client" if i % 2 else "therapist") + "_joined_at": now}), range(8)))
    with SessionLocal() as db:
        [row] = db.scalars(select(CallSession).where(CallSession.booking_id == booking)).all()
        assert row.client_joined_at and row.therapist_joined_at
