"""The intake form a therapist writes, and Hindi questionnaires."""
from __future__ import annotations

import pytest
from test_regressions import _alerts, _book, web, world  # noqa: F401

from backend.app.db import SessionLocal
from backend.app.instruments import HINDI, INSTRUMENTS
from backend.app.models import Assessment, User

ASKED = [{"id": "why", "label": "What brings you here?", "type": "long_text", "required": True},
         {"id": "harm", "label": "Have you had thoughts of suicide?", "type": "yes_no", "required": True},
         {"id": "when", "label": "Best time to call?", "type": "choice", "options": ["Morning", "Evening"]}]


def _save(world, fields=ASKED):
    return web.put("/therapists/me/intake-form", json={"fields": fields}, headers=world["therapist"])


def _send(world, booking, **answers):
    return web.post(f"/bookings/{booking}/intake-response", json={"answers": answers}, headers=world["client"])


def test_a_therapist_writes_their_own_form_and_old_answers_keep_their_questions(world) -> None:
    assert _save(world).json()["own"] is True
    booking = _book(world).json()["id"]
    assert [f["type"] for f in web.get(f"/bookings/{booking}/intake-form", headers=world["client"]).json()["fields"]] == ["long_text", "yes_no", "choice"]
    assert _send(world, booking, why="Sleep", harm="no", when="Noon").status_code == 422  # not one of the choices
    assert "What brings you here?" in _send(world, booking, harm="no").json()["detail"]
    sent = _send(world, booking, why="Sleep", harm="no", when="Morning")
    assert sent.status_code == 200 and sent.json()["safety"]["flagged"] is False
    _save(world, [{"id": "new", "label": "Something else"}])
    kept = web.get(f"/bookings/{booking}/intake-response", headers=world["therapist"]).json()
    assert [q["label"] for q in kept["questions"]] == [f["label"] for f in ASKED] and kept["answers"]["when"] == "Morning"
    assert _alerts(world["ids"]["client"]) == 0
    assert web.get("/client/export", headers=world["client"]).json()["intake_answers"][0]["answers"]["Best time to call?"] == "Morning"


@pytest.mark.parametrize("complete", [True, False])
def test_yes_to_a_question_about_self_harm_is_a_crisis(world, complete) -> None:
    _save(world)
    booking = _book(world).json()["id"]
    answer = _send(world, booking, harm="yes", **({"why": "Sleep"} if complete else {}))
    assert answer.status_code == 200 and "14416" in answer.json()["safety"]["message"]
    assert _alerts(world["ids"]["client"]) == 1


@pytest.mark.parametrize("bad", [[], [{"id": "a", "label": " "}], [{"id": "a", "label": "x"}, {"id": "a", "label": "y"}], [{"id": "a", "label": "x", "type": "choice", "options": ["one"]}],
                                 [{"id": "a b", "label": "x"}], [{"id": f"q{i}", "label": "x"} for i in range(26)]])
def test_a_form_that_makes_no_sense_is_refused(world, bad) -> None:
    assert _save(world, bad).status_code == 422


def test_only_a_therapist_edits_a_form(world) -> None:
    for who in ("client", "owner"):
        assert web.get("/therapists/me/intake-form", headers=world[who]).status_code == 403
        assert web.put("/therapists/me/intake-form", json={"fields": ASKED}, headers=world[who]).status_code == 403


def test_hindi_questionnaires_match_the_english_ones_item_by_item() -> None:
    for kind, hindi in HINDI.items():
        assert len(hindi.items) == len(INSTRUMENTS[kind].items) and len(hindi.options) == len(INSTRUMENTS[kind].options)


def test_a_hindi_client_reads_hindi_where_a_published_form_exists(world) -> None:
    with SessionLocal() as db:
        db.get_one(User, world["ids"]["client"]).language = "hi"
        db.commit()
    tests = {i["type"]: i for i in web.get("/screening/instruments", headers=world["client"]).json()["items"]}
    assert tests["PHQ9"]["language"] == "hi" and tests["PHQ9"]["items"][8].startswith("ऐसे विचार") and [o["score"] for o in tests["PHQ9"]["options"]] == [0, 1, 2, 3]
    assert tests["K10"]["language"] == "en" and tests["K10"]["items"][0].startswith("tired")
    _book(world)
    done = web.post("/client/screenings", json={"type": "PHQ9", "answers": [0] * 8 + [1], "language": "hi"}, headers=world["client"]).json()
    assert done["status"] == "crisis" and "14416" in done["message"]
    with SessionLocal() as db:
        assert db.query(Assessment).filter(Assessment.client_id == world["ids"]["client"]).one().language == "hi"
    seen = web.get("/screening/instruments", headers=world["therapist"]).json()["items"][0]
    assert seen["language"] == "en"  # a therapist reads the wording they know
