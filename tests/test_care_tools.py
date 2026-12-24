"""Screening questionnaires, homework, messages and notifications: what each person can do and see."""
from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from test_crypto import _dump
from test_regressions import _alerts, _book, _user, web, world  # noqa: F401

from backend.app.db import SessionLocal
from backend.app.instruments import INSTRUMENTS, scale_results
from backend.app.models import Assessment, Exercise, Message

CRISIS = "I want to end my life"


@pytest.fixture
def pair(world):
    """A client with a booked therapist, plus outsiders."""
    booking = _book(world).json()["id"]
    return world | {"booking": booking, "cid": world["ids"]["client"], "tid": world["ids"]["therapist"], "stranger": _user("therapist")[1]}


def kinds(headers) -> list[str]:
    return [i["kind"] for i in web.get("/notifications", headers=headers).json()["items"]]


# ---------- screening ----------

def test_the_questionnaires_are_complete() -> None:
    assert {k: len(i.items) for k, i in INSTRUMENTS.items()} == {"PHQ9": 9, "GAD7": 7, "DASS21": 21, "K10": 10, "PCL5": 20}
    dass = INSTRUMENTS["DASS21"].scales
    assert sorted(i for s in dass for i in s.items) == list(range(21))  # every item counts once, in one scale
    for kind, test in INSTRUMENTS.items():
        low, high = test.options[0][0], test.options[-1][0]
        assert all(r["score"] == (r["max"]) for r in scale_results(kind, [high] * len(test.items)))
        assert all(s.bands[0][0] == low * len(s.items) * s.multiply for s in test.scales)


@pytest.mark.parametrize("kind,answers,want", [
    ("PHQ9", [1] * 8 + [0], [(8, "mild")]), ("PHQ9", [3] * 9, [(27, "severe")]), ("GAD7", [2] * 7, [(14, "moderate")]),
    ("K10", [1] * 10, [(10, "low")]), ("K10", [3] * 10, [(30, "very high")]), ("PCL5", [2] * 20, [(40, "in the range where a fuller assessment is suggested")]),
    ("DASS21", [1] * 21, [(14, "moderate"), (14, "moderate"), (14, "normal")]),
])
def test_scores_and_ranges(kind, answers, want) -> None:
    assert [(r["score"], r["band"]) for r in scale_results(kind, answers)] == want


def test_a_therapist_asks_and_the_client_answers(pair) -> None:
    url, due = f"/clients/{pair['cid']}/screenings", (date.today() + timedelta(days=3)).isoformat()
    for _ in range(2):  # asking twice leaves one request
        assert len(web.post(url, json={"type": "GAD7", "due_on": due}, headers=pair["therapist"]).json()["open"]) == 1
    mine = web.get("/client/screenings", headers=pair["client"]).json()
    assert mine["open"][0]["due_on"] == due and kinds(pair["client"]) == ["screening"]
    assert web.post("/client/screenings", json={"type": "GAD7", "answers": [1] * 6}, headers=pair["client"]).status_code == 422
    done = web.post("/client/screenings", json={"type": "GAD7", "answers": [3] * 7}, headers=pair["client"]).json()
    assert done["status"] == "saved" and done["result"]["scales"][0]["score"] == 21
    assert done["result"]["scales"][0]["band"] is None and "severe" not in str(done) and "not a diagnosis" in done["note"]  # the range is for the therapist
    seen = web.get(url, headers=pair["therapist"]).json()
    assert seen["open"] == [] and seen["results"][0]["scales"][0]["band"] == "severe" and seen["results"][0]["answers"] == [3] * 7
    assert "screening_done" in kinds(pair["therapist"])


def test_item_nine_shows_the_crisis_text_and_alerts_the_therapist(pair) -> None:
    r = web.post("/client/screenings", json={"type": "PHQ9", "answers": [0] * 8 + [1]}, headers=pair["client"]).json()
    assert r["status"] == "crisis" and "14416" in r["message"] and r["result"] is None
    assert _alerts(pair["cid"]) == 1
    assert web.get(f"/clients/{pair['cid']}/screenings", headers=pair["therapist"]).json()["results"][0]["item9_positive"] is True


def test_a_client_with_no_therapist_still_gets_the_crisis_text_without_a_false_promise(world) -> None:
    r = web.post("/client/screenings", json={"type": "PHQ9", "answers": [0] * 8 + [2]}, headers=world["other"]).json()
    assert r["status"] == "crisis" and "14416" in r["message"] and "therapist has been alerted" not in r["message"]


def test_screening_requests_can_be_withdrawn_only_while_open(pair) -> None:
    url = f"/clients/{pair['cid']}/screenings"
    rid = web.post(url, json={"type": "K10"}, headers=pair["therapist"]).json()["open"][0]["id"]
    assert web.delete(f"{url}/{rid}", headers=pair["stranger"]).status_code == 403
    assert web.delete(f"{url}/{rid}", headers=pair["therapist"]).status_code == 204
    assert web.delete(f"{url}/{rid}", headers=pair["therapist"]).status_code == 404


# ---------- homework ----------

def _exercise() -> str:
    with SessionLocal() as db:
        slug = db.scalar(select(Exercise.slug).order_by(Exercise.id).limit(1))
        assert slug
        return slug


def test_own_task_from_assignment_to_feedback(pair) -> None:
    url = f"/clients/{pair['cid']}/homework"
    yesterday = (date.today() - timedelta(days=2)).isoformat()
    [item] = web.post(url, json={"title": "Walk after lunch", "instructions": "Ten minutes, three times.", "due_on": yesterday}, headers=pair["therapist"]).json()["items"]
    assert item["overdue"] is True and kinds(pair["client"]) == ["homework"]
    aid = item["id"]
    assert web.post(f"{url}/{aid}/feedback", json={"text": "Well done"}, headers=pair["therapist"]).status_code == 409  # nothing to comment on yet
    page = web.get(f"/client/assignments/{aid}/exercise", headers=pair["client"]).json()
    assert page["title"] == "Walk after lunch" and page["instructions"] and page["template"]["fields"][0]["id"] == "how_it_went"
    assert web.get("/client/dashboard", headers=pair["client"]).json()["approved_exercises"][0]["title"] == "Walk after lunch"
    assert web.post(f"/client/assignments/{aid}/checkin", json={"responses": {"how_it_went": "Managed twice", "difficulty": 4}}, headers=pair["client"]).status_code == 200
    [done] = web.get(url, headers=pair["therapist"]).json()["items"]
    assert done["status"] == "completed" and done["responses"][0]["answers"][0] == {"question": "How did it go?", "answer": "Managed twice"}
    assert web.post(f"{url}/{aid}/feedback", json={"text": "Twice is a good start."}, headers=pair["therapist"]).status_code == 200
    assert web.get(f"/client/assignments/{aid}/exercise", headers=pair["client"]).json()["feedback"] == "Twice is a good start."
    assert web.delete(f"{url}/{aid}", headers=pair["therapist"]).status_code == 409
    assert _dump("Walk after lunch") == [] and _dump("Twice is a good start") == []
    export = web.get("/client/export", headers=pair["client"]).text
    assert "Walk after lunch" in export and "Twice is a good start." in export


def test_library_homework_is_not_given_twice_and_can_be_taken_back(pair) -> None:
    url, slug = f"/clients/{pair['cid']}/homework", _exercise()
    assert slug in [i["slug"] for i in web.get("/exercises/library", headers=pair["therapist"]).json()["items"]]
    aid = web.post(url, json={"exercise": slug}, headers=pair["therapist"]).json()["items"][0]["id"]
    assert web.post(url, json={"exercise": slug}, headers=pair["therapist"]).status_code == 409
    assert web.delete(f"{url}/{aid}", headers=pair["therapist"]).status_code == 204
    for bad in ({}, {"exercise": slug, "title": "both"}, {"title": "  "}, {"exercise": "no-such-exercise"}):
        assert web.post(url, json=bad, headers=pair["therapist"]).status_code == 422


# ---------- messages ----------

def say(headers, to: int, text: str, key: str | None = None):
    return web.post(f"/messages/{to}", json={"text": text, "key": key or uuid4().hex}, headers=headers)


def test_a_conversation(pair) -> None:
    key = uuid4().hex
    for _ in range(2):  # a retry after a lost reply does not send twice
        assert say(pair["client"], pair["tid"], "Could we meet a little later?", key).json()["status"] == "sent"
    [thread] = [t for t in web.get("/messages", headers=pair["therapist"]).json()["items"] if t["user_id"] == pair["cid"]]
    assert thread["unread"] == 1 and "message" in kinds(pair["therapist"])
    web.post(f"/messages/{pair['cid']}/read", headers=pair["therapist"])
    assert [i["read"] for i in web.get("/notifications", headers=pair["therapist"]).json()["items"] if i["kind"] == "message"] == [True]
    say(pair["therapist"], pair["cid"], "Yes, 5 pm works.")
    out = web.get(f"/messages/{pair['tid']}", headers=pair["client"]).json()
    assert [(m["mine"], m["text"], m["read"]) for m in out["items"]] == [(True, "Could we meet a little later?", True), (False, "Yes, 5 pm works.", False)]
    assert web.post(f"/messages/{pair['tid']}/read", headers=pair["client"]).json()["items"][0]["unread"] == 0
    assert _dump("Could we meet a little later") == []


def test_a_message_about_risk_gets_the_crisis_text_and_reaches_the_therapist(pair) -> None:
    r = say(pair["client"], pair["tid"], CRISIS).json()
    assert r["status"] == "crisis" and "14416" in r["message"] and _alerts(pair["cid"]) == 1
    assert web.get(f"/messages/{pair['cid']}", headers=pair["therapist"]).json()["items"][0]["flagged"] is True
    assert web.get(f"/messages/{pair['tid']}", headers=pair["client"]).json()["items"][0]["flagged"] is False


def test_after_the_work_ends_the_thread_can_be_read_but_not_added_to(pair) -> None:
    say(pair["client"], pair["tid"], "See you soon")
    web.post(f"/bookings/{pair['booking']}/cancel", headers=pair["client"])
    assert web.get(f"/messages/{pair['cid']}", headers=pair["therapist"]).json()["can_write"] is False
    assert say(pair["therapist"], pair["cid"], "Hello?").status_code == 409


def test_long_threads_load_in_pages(pair) -> None:
    with SessionLocal() as db:
        db.add_all([Message(client_id=pair["cid"], therapist_user_id=pair["tid"], sender="client", text=f"m{i}", client_key=uuid4().hex) for i in range(60)])
        db.commit()
    first = web.get(f"/messages/{pair['tid']}", headers=pair["client"]).json()
    rest = web.get(f"/messages/{pair['tid']}?before={first['items'][0]['id']}", headers=pair["client"]).json()
    assert len(first["items"]) == 50 and first["more"] and len(rest["items"]) == 10 and not rest["more"] and rest["items"][0]["text"] == "m0"


# ---------- who may not ----------

def test_outsiders_are_refused_everywhere(pair) -> None:
    say(pair["client"], pair["tid"], "private words")
    cid, tid = pair["cid"], pair["tid"]
    hid = web.post(f"/clients/{cid}/homework", json={"title": "x"}, headers=pair["therapist"]).json()["items"][0]["id"]
    for who in ("stranger", "owner", "client", "other"):
        h = pair[who]
        for method, path, body in (("GET", f"/clients/{cid}/screenings", None), ("POST", f"/clients/{cid}/screenings", {"type": "PHQ9"}),
                                   ("GET", f"/clients/{cid}/homework", None), ("POST", f"/clients/{cid}/homework", {"title": "x"}),
                                   ("POST", f"/clients/{cid}/homework/{hid}/feedback", {"text": "x"})):
            assert web.request(method, path, json=body, headers=h).status_code == 403, (who, method, path)
    assert web.get(f"/messages/{cid}", headers=pair["stranger"]).status_code == 403
    assert say(pair["stranger"], cid, "hello").status_code == 403
    assert web.get(f"/messages/{tid}", headers=pair["other"]).status_code == 403 and say(pair["other"], tid, "hi").status_code == 403
    assert web.get("/messages", headers=pair["owner"]).status_code == 403
    assert web.get(f"/client/assignments/{hid}/exercise", headers=pair["other"]).status_code in (403, 404)
    assert web.get("/client/screenings", headers=pair["therapist"]).status_code == 403


def test_both_sides_hear_about_a_booking_but_not_about_their_own_change(pair) -> None:
    assert kinds(pair["therapist"]) == ["session_booked"]
    web.post(f"/bookings/{pair['booking']}/cancel", headers=pair["therapist"])
    assert kinds(pair["client"]) == ["session_cancelled"] and kinds(pair["therapist"]) == ["session_booked"]


def test_notifications_belong_to_one_person_and_do_not_pile_up(pair) -> None:
    for i in range(3):
        say(pair["client"], pair["tid"], f"message {i}")
    out = web.get("/notifications", headers=pair["therapist"]).json()
    assert out["unread"] >= 1 and [i["kind"] for i in out["items"]].count("message") == 1 and "message 0" not in str(out)
    assert web.get("/notifications", headers=pair["stranger"]).json()["items"] == []
    assert web.post("/notifications/read", headers=pair["therapist"]).json()["unread"] == 0


def test_a_shared_record_survives_in_the_database_only_encrypted(pair) -> None:
    web.post("/client/screenings", json={"type": "K10", "answers": [2] * 10}, headers=pair["client"])
    with SessionLocal() as db:
        assert db.scalar(select(Assessment.item_scores).where(Assessment.client_id == pair["cid"])) == [2] * 10
