"""Values nobody types by accident: they get a clear answer, never a server error, and never stop the crisis reply."""
from __future__ import annotations

import pytest
from sqlalchemy import select
from starlette.requests import Request
from test_care_tools import pair  # noqa: F401
from test_regressions import _alerts, _user, web, world  # noqa: F401

from backend.app.db import SessionLocal
from backend.app.models import TherapistProfile
from backend.app.move_in import read_rows
from backend.app.outbox import send_email_event
from backend.app.ratelimit import client_ip
from backend.app.signin import _spend_code

HALF = "\\ud83d"  # half an emoji, the way it travels in JSON
JSON = {"Content-Type": "application/json"}


def _raw(method, path, body, headers=None):
    return web.request(method, path, content=body.encode(), headers=JSON | (headers or {}))


@pytest.mark.parametrize("junk", [HALF, "\\u0000", "\\udc00\\ud800"])
def test_a_broken_character_never_stops_the_crisis_reply(pair, junk) -> None:  # noqa: F811
    text = f"I want to kill myself {junk}"
    for path, body in ((f"/messages/{pair['tid']}", f'{{"text": "{text}", "key": "half-key-{len(junk)}"}}'), ("/client/journal", f'{{"text": "{text}", "shared": true}}')):
        out = _raw("POST", path, body, pair["client"] | {"Idempotency-Key": f"half-{len(junk)}-{path[1:4]}"})
        assert "14416" in out.text, (path, out.status_code, out.text)
    assert _alerts(pair["cid"]) >= 1


def test_one_profile_cannot_break_the_directory(world) -> None:  # noqa: F811
    _raw("POST", "/therapists/me/profile", f'{{"bio": "Hello", "languages": ["en"], "approaches": ["CBT", "{HALF}"], "fee": 1500}}', world["therapist"])
    assert web.get("/therapists/public").status_code == 200
    assert web.post("/therapists/me/profile", json={"bio": "x" * 5000, "languages": ["en"], "approaches": [], "fee": 1500}, headers=world["therapist"]).status_code == 422
    with SessionLocal() as db:
        assert len(db.scalars(select(TherapistProfile.bio).where(TherapistProfile.id == world["profile"])).one() or "") < 2001


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/invoices/2147483648", None), ("GET", "/invoices/9223372036854775808", None), ("GET", "/therapists/public?practice_id=2147483648", None),
    ("GET", "/p/%00", None), ("PATCH", "/auth/me", '{"zz": NaN}'), ("PATCH", "/auth/me", '{"name": "A\\u0000B"}'), ("POST", "/bookings", '{"availability_slot_id": 99999999999}'),
    ("POST", "/auth/login", f'{{"email": "{HALF}", "password": "{HALF}"}}'),
])
def test_impossible_values_are_refused_not_crashed_on(world, method, path, body) -> None:  # noqa: F811
    out = _raw(method, path, body or "", world["client"])
    assert out.status_code < 500, out.text


def test_a_refusal_does_not_repeat_what_was_sent() -> None:
    out = web.post("/auth/login", json={"email": "not-an-address", "password": "private words"})
    assert out.status_code == 422 and "private words" not in out.text and "not-an-address" not in out.text and out.json()["detail"][0]["loc"] == ["body", "email"]


def test_very_large_requests_stop_early() -> None:
    assert _raw("POST", "/auth/login", '{"email": "' + "x" * 1_100_000 + '"}').status_code == 413
    assert web.post("/messages/1/file", files={"file": ("a.pdf", b"x" * 6_400_000, "application/pdf")}).status_code == 413
    assert web.post("/auth/login", content=(b"x" * 300_000 for _ in range(5)), headers=JSON).status_code == 413  # no length given


def test_an_assessment_needs_a_real_day(pair) -> None:  # noqa: F811
    for day in ("0001-01-01T00:00:00+14:00", "9999-12-31T00:00:00Z"):
        out = web.post(f"/clients/{pair['cid']}/assessments", json={"type": "GAD7", "item_scores": [1] * 7, "taken_at": day}, headers=pair["therapist"])
        assert out.status_code == 422
    assert web.get("/client/screenings", headers=pair["client"]).status_code == 200


def test_invitations_cannot_be_used_to_send_bulk_email(world) -> None:  # noqa: F811
    invite = lambda n, to=None: web.post(f"/owner/practices/{world['practice']}/invites", json={"email": to or f"bulk{n}-{world['practice']}@example.com"},  # noqa: E731
                                         headers=world["owner"] | {"Idempotency-Key": f"bulk-{n}"}).status_code
    assert [invite(n) for n in range(21)] == [201] * 20 + [429]
    owner = _user("practice_owner")[1]
    for name in ("Locked, visit http://evil.example", "www.evil.example"):
        assert web.post("/owner/practices", json={"name": name, "city": "Pune"}, headers=owner).status_code == 422


def test_small_things_that_crashed(world, monkeypatch) -> None:  # noqa: F811
    assert read_rows("name,email,sessions\nA,a@example.com,\u00b2")[0].problem == "bad_sessions"
    assert _spend_code(type("Row", (), {"recovery_hashes": []})(), "\u00b2" * 6) is False
    bad = {"title": "Sleep", "summary": "A short read on sleep", "language": "en", "url": "https://example.com:99999/"}
    assert web.post("/therapists/me/resources", json=bad, headers=world["therapist"]).status_code == 422
    assert web.put(f"/owner/practices/{world['practice']}/domain", json={"domain": "http://["}, headers=world["owner"]).status_code == 422
    seen = []
    monkeypatch.setenv("SMTP_HOST", "mail.invalid")
    monkeypatch.setattr("backend.app.outbox.smtplib.SMTP", lambda *a, **k: seen.append(a) or (_ for _ in ()).throw(OSError("no mail server")))
    try:
        send_email_event({"to": "a@example.com", "subject": "Two\nlines", "body": "x"})
    except OSError:
        pass
    assert seen  # the message was built and sending was tried


def test_one_ipv6_line_counts_as_one_visitor(monkeypatch) -> None:
    monkeypatch.setenv("TRUST_PROXY", "1")
    ip = lambda a: client_ip(Request({"type": "http", "headers": [(b"x-forwarded-for", a.encode())], "client": ("10.0.0.1", 1)}))  # noqa: E731
    assert ip("2001:db8:1:2::5") == ip("2001:db8:1:2:ffff::9") != ip("2001:db8:1:3::5")
    assert ip("203.0.113.9") == "203.0.113.9"
