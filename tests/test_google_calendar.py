"""Google Calendar against a stand-in for Google: what is written there, what is read, and what happens when it says no."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_regressions import _book, web, world  # noqa: F401

from backend.app import google_calendar as gc
from backend.app.db import SessionLocal
from backend.app.main import app
from backend.app.models import AvailabilitySlot, CalendarBusy, CalendarLink, Notification


class Google:
    """Answers httpx.request the way Google does, and remembers."""

    def __init__(self) -> None:
        self.calendars: dict[str, dict[str, dict]] = {}
        self.busy: list[tuple[datetime, datetime]] = []
        self.scope, self.withdrawn, self.down, self.revoked, self.writes = " ".join(gc.SCOPES), False, False, 0, 0

    def __call__(self, method, url, *, json=None, data=None, headers=None, timeout=None):
        def reply(status: int, body: dict | None = None) -> httpx.Response:
            return httpx.Response(status, json=body or {}, request=httpx.Request(method, url))

        if self.down:
            raise httpx.ConnectError("no network")
        if url == gc.REVOKE:
            self.revoked += 1
            return reply(200)
        if url == gc.GOOGLE_TOKEN:
            return reply(400, {"error": "invalid_grant"}) if self.withdrawn else reply(200, {"access_token": "a", "refresh_token": "the-refresh-token", "scope": self.scope})
        assert headers == {"Authorization": "Bearer a"}
        path = url.removeprefix(gc.API).strip("/").split("/")
        if path == ["freeBusy"]:
            a, b = (datetime.fromisoformat(json[k]) for k in ("timeMin", "timeMax"))
            return reply(200, {"calendars": {"primary": {"busy": [{"start": s.isoformat().replace("+00:00", "Z"), "end": e.isoformat().replace("+00:00", "Z")} for s, e in self.busy if s < b and e > a]}}})
        if path == ["calendars"]:
            name = f"cal{len(self.calendars) + 1}"
            self.calendars[name] = {}
            return reply(200, {"id": name})
        self.writes += 1
        events = self.calendars.get(path[1])
        if events is None:
            return reply(404)
        if method == "POST":
            events[json["id"]] = json
        elif path[3] not in events:
            return reply(404)
        elif method == "DELETE":
            del events[path[3]]
        else:
            events[path[3]] = json
        return reply(200)


@pytest.fixture
def google(monkeypatch):
    for k, v in (("GOOGLE_CLIENT_ID", "id"), ("GOOGLE_CLIENT_SECRET", "secret"), ("GOOGLE_CALENDAR", "1"), ("PUBLIC_BASE_URL", "http://testserver")):
        monkeypatch.setenv(k, v)
    fake = Google()
    monkeypatch.setattr(gc.httpx, "request", fake)
    return fake


def _connect(headers, **change) -> str:
    c = TestClient(app)
    r = c.get("/therapists/me/calendar/google", headers=headers, follow_redirects=False)
    assert r.status_code == 303, r.text
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    assert q["access_type"] == "offline" and q["scope"].split() == list(gc.SCOPES)
    if change.pop("without_cookie", False):
        c.cookies.clear()
    return c.get("/calendar/google/callback", params={"state": q["state"], "code": "abc"} | change, headers=headers, follow_redirects=False).headers["location"].split("=")[1]


def _slots(world) -> list[int]:
    return [s["id"] for s in web.get(f"/therapists/{world['profile']}/availability").json()["items"]]


def test_sessions_go_to_google_without_a_name(world, google) -> None:
    booking = _book(world).json()["id"]
    assert _connect(world["therapist"]) == "connected"  # the first round runs at once
    event = google.calendars["cal1"][f"saarthis{booking}"]
    assert event["summary"] == "Saarthi session" and "client" not in str(event).lower()
    writes = google.writes
    assert gc.sync_one(world["ids"]["therapist"]) and google.writes == writes  # nothing changed, nothing sent
    with SessionLocal() as db:
        assert "the-refresh-token" not in db.scalar(text("SELECT refresh_token FROM calendar_links WHERE user_id = :u"), {"u": world["ids"]["therapist"]})
    web.post(f"/bookings/{booking}/cancel", headers=world["client"])
    assert gc.sync_one(world["ids"]["therapist"]) and google.calendars["cal1"] == {}
    _book(world, slot=1)
    google.calendars.clear()  # the therapist deleted the Saarthi calendar
    assert gc.sync_one(world["ids"]["therapist"]) and len(google.calendars["cal1"]) == 1


def test_busy_times_are_not_offered_or_booked(world, google) -> None:
    with SessionLocal() as db:
        slot = db.get_one(AvailabilitySlot, world["slots"][0])
        google.busy = [(slot.starts_at + timedelta(minutes=10), slot.starts_at + timedelta(minutes=20))]
    assert set(_slots(world)) == set(world["slots"])
    _connect(world["therapist"])
    assert world["slots"][0] not in _slots(world) and world["slots"][1] in _slots(world)
    assert _book(world).status_code == 409
    mine = web.get("/therapists/me/availability", headers=world["therapist"]).json()["items"]
    assert [s["id"] for s in mine if s["elsewhere"]] == [world["slots"][0]]
    google.busy = []
    gc.sync_one(world["ids"]["therapist"])
    assert _book(world).status_code == 200


def test_trouble_at_google_keeps_what_is_known_and_a_withdrawn_permission_is_told(world, google) -> None:
    now, uid = datetime.now(timezone.utc), world["ids"]["therapist"]
    google.busy = [(now + timedelta(days=1), now + timedelta(days=9))]
    _connect(world["therapist"])
    assert _slots(world) == []
    google.down = True
    assert gc.sync_one(uid) is False and _slots(world) == []
    google.down, google.withdrawn = False, True
    assert gc.sync_one(uid) is False and set(_slots(world)) == set(world["slots"])
    state = web.get("/therapists/me/calendar", headers={**world["therapist"], "Host": "testserver"}).json()
    assert state["broken"] and state["connected"] and gc.sync_one(uid) is False
    with SessionLocal() as db:
        assert db.query(Notification).filter_by(user_id=uid, kind="calendar_broken").count() == 1
    google.withdrawn = False
    assert _connect(world["therapist"]) == "connected"
    assert web.delete("/therapists/me/calendar", headers=world["therapist"]).json()["connected"] is False and google.revoked == 1
    with SessionLocal() as db:
        assert db.query(CalendarLink).filter_by(user_id=uid).count() == 0 and db.query(CalendarBusy).filter_by(user_id=uid).count() == 0


def test_nobody_can_connect_a_calendar_for_someone_else(world, google) -> None:
    assert _connect(world["therapist"], state="wrong") == "failed"
    assert _connect(world["therapist"], without_cookie=True) == "failed"  # no flow of their own: a planted link
    google.scope = gc.SCOPES[0]
    assert _connect(world["therapist"]) == "partial"
    with SessionLocal() as db:
        assert db.query(CalendarLink).filter_by(user_id=world["ids"]["therapist"]).count() == 0
    for who in ("client", "owner"):
        assert web.get("/therapists/me/calendar", headers=world[who]).status_code == 403
        assert web.get("/therapists/me/calendar/google", headers=world[who], follow_redirects=False).status_code == 403


def test_it_stays_hidden_until_it_is_switched_on(world, google, monkeypatch) -> None:
    monkeypatch.setenv("GOOGLE_CALENDAR", "0")
    assert web.get("/therapists/me/calendar", headers=world["therapist"]).json()["available"] is False
    assert web.get("/therapists/me/calendar/google", headers=world["therapist"], follow_redirects=False).status_code == 404
    assert gc.sync_due() == 0
