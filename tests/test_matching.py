"""Finding a therapist by a few choices, cards for shared links, and a practice that requires two-step login."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import update
from test_regressions import _book, _user, web, world  # noqa: F401

from backend.app.db import SessionLocal
from backend.app.models import AvailabilitySlot, Practice, TherapistProfile
from backend.app.signin import totp

IST = ZoneInfo("Asia/Kolkata")


def _set(world, **values) -> None:
    with SessionLocal() as db:
        db.execute(update(TherapistProfile).where(TherapistProfile.id == world["profile"]).values(**values))
        db.commit()


def _practice(world, **values) -> None:
    with SessionLocal() as db:
        db.execute(update(Practice).where(Practice.id == world["practice"]).values(**values))
        db.commit()


def _match(world, **choices) -> list[dict]:
    r = web.post("/match", json={"practice_id": world["practice"]} | choices)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_a_match_says_which_wishes_it_meets(world) -> None:
    _set(world, specialisations=["insomnia", "exam stress"])
    _practice(world, session_formats=["online"])
    [m] = _match(world, concerns=["sleep", "grief"], language="hi", max_fee=1500, format="online")
    assert {(r["kind"], r["concern"]): r["met"] for r in m["reasons"]} == {("concern", "sleep"): True, ("concern", "grief"): False, ("language", None): False, ("fee", None): True, ("format", None): True}
    assert m["therapist"]["id"] == world["profile"] and m["next_free"]
    assert _match(world, concerns=["grief"]) == [] and len(_match(world)) == 1
    assert _match(world, max_fee=1000)[0]["reasons"] == [{"kind": "fee", "met": False, "concern": None}]
    assert web.post("/match", json={"concerns": ["I feel sad"]}).status_code == 422  # choices only


def test_a_match_knows_the_time_of_day_and_skips_taken_times(world) -> None:
    day = (datetime.now(IST) + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    with SessionLocal() as db:
        for slot, hour in zip(world["slots"], (9, 19), strict=True):
            db.execute(update(AvailabilitySlot).where(AvailabilitySlot.id == slot).values(starts_at=day.replace(hour=hour), ends_at=day.replace(hour=hour, minute=50)))
        db.commit()
    at = datetime.fromisoformat(_match(world, time="evening")[0]["next_free"])
    assert at == day.replace(hour=19) and _match(world, time="morning")[0]["reasons"][0]["met"] is True
    assert _match(world, time="afternoon")[0]["reasons"][0]["met"] is False and _match(world, time="weekend")[0]["reasons"][0]["met"] is False
    _book(world)
    assert _match(world, time="morning")[0]["reasons"][0]["met"] is False


def test_unlisted_therapists_are_never_matched(world) -> None:
    _set(world, verified=False)
    assert _match(world) == []
    _set(world, verified=True, left_practice_at=datetime.now(timezone.utc))
    assert _match(world) == []
    _set(world, left_practice_at=None)
    _practice(world, status="draft")
    assert _match(world) == []


def test_a_shared_link_shows_the_practice_and_only_a_public_one(world) -> None:
    slug = f"card-{uuid4().hex[:8]}"
    _practice(world, slug=slug, name="Calm <b>Minds</b>")
    r = web.get("/link-preview", params={"path": f"/p/{slug}"})
    assert 'og:title" content="Calm &lt;b&gt;Minds&lt;/b&gt;"' in r.text and "Approved text" in r.text and "<b>" not in r.text
    assert f"/p/{slug}</loc>" in web.get("/sitemap.xml").text
    _practice(world, status="draft")
    hidden = web.get("/link-preview", params={"path": f"/p/{slug}"})
    assert hidden.status_code == 404 and "Minds" not in hidden.text and slug not in web.get("/sitemap.xml").text
    assert web.get("/link-preview").status_code == 200


# ---------- a practice that requires two-step login ----------

def _turn_on(headers) -> None:
    secret = web.post("/account/two-step/start", json={"password": "secret1234"}, headers=headers).json()["secret"]
    assert web.post("/account/two-step/confirm", json={"code": totp(secret, int(time.time()) // 30)}, headers=headers).status_code == 200


def test_staff_must_turn_on_two_step_login_when_the_practice_requires_it(world) -> None:
    rule = f"/owner/practices/{world['practice']}/safety"
    assert web.put(rule, json={"two_step_required": True}, headers=world["owner"]).status_code == 409  # the owner goes first
    _turn_on(world["owner"])
    assert web.put(rule, json={"two_step_required": True}, headers=world["owner"]).json() == {"two_step_required": True, "team": 1, "ready": 0}
    blocked = web.get("/therapists/me/bookings", headers=world["therapist"])
    assert blocked.status_code == 403 and "two-step" in blocked.json()["detail"]
    assert web.get("/auth/me", headers=world["therapist"]).json()["needs_two_step"] is True and web.get("/account/security", headers=world["therapist"]).status_code == 200
    assert web.get("/client/bookings", headers=world["client"]).status_code == 200  # clients are not asked
    _turn_on(world["therapist"])
    assert web.get("/therapists/me/bookings", headers=world["therapist"]).status_code == 200 and web.get("/auth/me", headers=world["therapist"]).json()["needs_two_step"] is False
    assert web.get(rule, headers=world["owner"]).json()["ready"] == 1
    assert web.post("/account/two-step/stop", json={"password": "secret1234", "code": "123456"}, headers=world["therapist"]).status_code == 409
    web.put(rule, json={"two_step_required": False}, headers=world["owner"])
    for who in ("client", "therapist"):
        assert web.get(rule, headers=world[who]).status_code == 403 and web.put(rule, json={"two_step_required": True}, headers=world[who]).status_code == 403


def test_another_owner_cannot_change_the_rule(world) -> None:
    _, stranger = _user("practice_owner")
    assert web.put(f"/owner/practices/{world['practice']}/safety", json={"two_step_required": True}, headers=stranger).status_code == 403
