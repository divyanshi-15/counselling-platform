"""Inviting a therapist's existing clients from a pasted list."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, update
from test_crypto import _dump
from test_regressions import _book, _user, web, world  # noqa: F401

from backend.app.db import SessionLocal
from backend.app.main import app
from backend.app.models import AuditLog, ClientInvite, OutboxEvent, Practice, TherapistProfile, User
from backend.app.move_in import read_rows

URL = "/therapists/me/clients/import"
PW = "a long password"


def _send(world, text: str, send: bool = True) -> dict:
    r = web.post(URL, json={"text": text, "send": send}, headers=world["therapist"])
    assert r.status_code == 200, r.text
    return r.json()


def _token(world, email: str, sessions: int = 0, name: str = "Meera Unusualname") -> str:
    return _send(world, f"{name}, {email}, {sessions}")["items"][0]["link"].split("token=")[1]


def _accept(token: str, headers=None, **more):
    return TestClient(app).post("/client-invites/accept", json={"token": token, **more}, headers=headers)


def _address() -> str:
    return f"moved-{uuid4().hex}@example.com"


def test_lists_in_the_shapes_people_keep_them() -> None:
    sheet = "Client Name\tMobile\tEmail\tSessions left\nAsha Rao\t98450 12345\tAsha@Example.com\t3\nNo Address\t\t\t\n\nRavi\t+91 98450 99999\travi@example.com\tlots"
    a, b, c = read_rows(sheet)
    assert (a.name, a.email, a.phone, a.sessions_paid, a.status) == ("Asha Rao", "asha@example.com", "919845012345", 3, "ready")
    assert b.problem == "no_email" and c.problem == "bad_sessions" and c.phone == "919845099999"
    plain = read_rows('asha@example.com;Asha;9845012345;4\nasha@example.com;Asha;;')
    assert (plain[0].name, plain[0].phone, plain[0].sessions_paid, plain[1].problem) == ("Asha", "919845012345", 4, "twice")
    assert read_rows('\ufeffनाम,ईमेल\n"राव, आशा",a@example.com\r\n')[0].name == "राव, आशा"
    assert read_rows("just a name")[0].problem == "no_email"


def test_checking_a_list_sends_nothing(world) -> None:
    email = _address()
    out = _send(world, f"Meera, {email}\nBad row", send=False)
    assert [r["status"] for r in out["items"]] == ["ready", "problem"] and out["items"][0]["link"] is None and out["sent"] is False
    with SessionLocal() as db:
        assert db.scalar(select(ClientInvite.id).where(ClientInvite.email == email)) is None
        assert not [e for e in db.scalars(select(OutboxEvent)) if email in str(e.payload)]


def test_a_client_moves_in_with_the_sessions_they_paid_for(world) -> None:
    email = _address()
    token = _token(world, email, sessions=1)
    assert _dump("Unusualname") == [] or set(_dump("Unusualname")) <= {"outbox_events"}  # the email itself, until it is sent
    look = web.post("/client-invites/preview", json={"token": token}).json()
    assert look["email"] == email and look["sessions_paid"] == 1 and look["has_account"] is False and look["practice"] == "Regression Practice"
    before = web.get("/therapists/me/clients", headers=world["therapist"]).json()
    assert before["clients"] == [] and before["invites"][0]["status"] == "pending"
    assert _accept(token).status_code == 422  # a new account needs a password
    phone = TestClient(app)
    assert phone.post("/client-invites/accept", json={"token": token, "password": PW, "language": "hi"}).json()["user"]["role"] == "client"
    assert phone.get("/auth/me").json()["language"] == "hi" and phone.get("/auth/me").json()["name"] == "Meera Unusualname"
    assert _accept(token, password=PW).status_code == 410
    after = web.get("/therapists/me/clients", headers=world["therapist"]).json()
    assert after["invites"] == [] and after["clients"][0]["sessions_left"] == 1
    uid = after["clients"][0]["id"]
    try:
        assert web.get(f"/clients/{uid}/case-plans", headers=world["therapist"]).json()["items"][0]["formulation_text"] == ""
        assert "client_joined" in web.get("/notifications", headers=world["therapist"]).text
        booked = phone.post("/bookings", json={"availability_slot_id": world["slots"][0]}, headers={"Origin": "http://testserver"})
        assert booked.status_code == 200, booked.text
        mine = phone.get("/client/packages").json()["items"][0]
        assert mine["left"] == 0 and mine["status"] == "used" and mine["invoice_id"] is None
        assert _send(world, f"Meera, {email}")["items"][0]["status"] == "client"  # no second invitation
    finally:
        with SessionLocal() as db:
            db.delete(db.get_one(User, uid))
            db.commit()


def test_an_existing_account_must_log_in_itself(world) -> None:
    with SessionLocal() as db:
        email = db.get_one(User, world["ids"]["client"]).email
    token = _token(world, email)
    assert _accept(token, password=PW).status_code == 401 and _accept(token, headers=world["other"]).status_code == 401
    assert web.get(f"/clients/{world['ids']['client']}/case-plans", headers=world["therapist"]).status_code == 403
    assert _accept(token, headers=world["client"]).status_code == 200
    assert web.get(f"/clients/{world['ids']['client']}/case-plans", headers=world["therapist"]).status_code == 200


def test_staff_addresses_declines_withdrawals_and_new_links(world) -> None:
    with SessionLocal() as db:
        staff = db.get_one(User, world["ids"]["owner"]).email
    assert _accept(_token(world, staff), headers=world["owner"]).status_code == 409
    email = _address()
    first, second = _token(world, email), _token(world, email)
    assert _accept(first, password=PW).status_code == 410
    assert web.post("/client-invites/decline", json={"token": second}).status_code == 204 and _accept(second, password=PW).status_code == 410
    row = next(i for i in web.get("/therapists/me/clients", headers=world["therapist"]).json()["invites"] if i["email"] == email)
    assert row["status"] == "declined"
    third = _token(world, email)
    with SessionLocal() as db:
        db.execute(update(ClientInvite).where(ClientInvite.email == email).values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
        db.commit()
    assert _accept(third, password=PW).status_code == 410
    out = web.delete(f"/therapists/me/clients/invites/{row['id']}", headers=world["therapist"]).json()
    assert email not in str(out)


def test_only_a_verified_therapist_in_a_practice_can_invite_and_only_their_own(world) -> None:
    body = {"text": "A, a@example.com", "send": True}
    uid, stranger = _user("therapist")
    try:
        for who in (world["client"], world["owner"]):
            assert web.post(URL, json=body, headers=who).status_code == 403 and web.get("/therapists/me/clients", headers=who).status_code == 403
        assert web.post(URL, json=body).status_code == 401
        assert web.post(URL, json=body, headers=stranger).status_code == 409
        _token(world, _address())
        invite = web.get("/therapists/me/clients", headers=world["therapist"]).json()["invites"][0]["id"]
        assert web.delete(f"/therapists/me/clients/invites/{invite}", headers=stranger).status_code == 404
        assert web.get("/therapists/me/clients", headers=stranger).json() == {"clients": [], "invites": []}
        with SessionLocal() as db:
            db.execute(update(TherapistProfile).where(TherapistProfile.id == world["profile"]).values(verified=False))
            db.commit()
        assert web.post(URL, json=body, headers=world["therapist"]).status_code == 409
    finally:
        with SessionLocal() as db:
            db.delete(db.get_one(User, uid))
            db.commit()


def test_the_link_uses_the_practices_own_address_once_it_is_live(world) -> None:
    assert "/continue#token=" in _send(world, f"A, {_address()}")["items"][0]["link"]
    host = f"{uuid4().hex}.example.org"
    with SessionLocal() as db:
        db.execute(update(Practice).where(Practice.id == world["practice"]).values(custom_domain=host, domain_live_at=datetime.now(timezone.utc)))
        db.commit()
    assert _send(world, f"A, {_address()}")["items"][0]["link"].startswith(f"https://{host}/continue#token=")
    with SessionLocal() as db:
        logged = db.scalars(select(AuditLog).where(AuditLog.action == "clients.invite", AuditLog.actor_id == world["ids"]["therapist"])).all()
        assert logged and all(set(row.details) == {"count"} for row in logged)


def test_booking_first_still_links_without_a_second_plan(world) -> None:
    _book(world)
    listed = web.get("/therapists/me/clients", headers=world["therapist"]).json()["clients"]
    assert [c["id"] for c in listed] == [world["ids"]["client"]] and listed[0]["next_session"] and listed[0]["last_session"] is None
