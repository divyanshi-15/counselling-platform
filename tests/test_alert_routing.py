"""Who an alert goes to when the client has changed therapist, and what a double approval does."""
from __future__ import annotations

import pytest
from sqlalchemy import select
from test_braindump import GOOD, Model, _actions, _approve, _post
from test_copilot import _h, world  # noqa: F401

from backend.app.agents import copilot
from backend.app.clinical import current_therapists
from backend.app.db import SessionLocal
from backend.app.models import Alert, Assignment, CasePlan, PendingAction, TherapySession, User


def test_alerts_follow_the_client_to_a_new_therapist(world) -> None:
    client, w = world
    with SessionLocal() as db:
        first = current_therapists(db, w["ca"].id)[0][0]
        other = db.scalar(select(User).where(User.id == w["tb"].id))
        db.add(CasePlan(client_id=w["ca"].id, therapist_user_id=other.id, version=1, approach="CBT", formulation_text="x", goals_json=[]))
        db.commit()
        assert first == w["ta"].id and current_therapists(db, w["ca"].id)[0][0] == other.id  # the plan alone is enough: no booking needed
        other.is_active = False
        db.commit()
        assert current_therapists(db, w["ca"].id)[0][0] == first  # a closed account hears nothing
        other.is_active = True
        db.commit()
    answers = {"type": "PHQ9", "answers": [0, 0, 0, 0, 0, 0, 0, 0, 1]}
    assert client.post("/client/screenings", json=answers, headers=_h(w["ca"])).json()["status"] == "crisis"
    with SessionLocal() as db:
        assert db.scalars(select(Alert.therapist_user_id).where(Alert.client_id == w["ca"].id, Alert.type == "risk")).all() == [w["tb"].id]


def test_two_approvals_give_an_exercise_once(world, monkeypatch) -> None:
    client, w = world
    monkeypatch.setattr(copilot, "call_model", Model(GOOD, GOOD))
    _post(client, w["ca"])
    _post(client, w["ca"])
    for action in _actions(w["ca"].id):
        assert _approve(client, w["ta"], action).status_code == 200
    with SessionLocal() as db:
        assert len(db.scalars(select(Assignment).where(Assignment.client_id == w["ca"].id)).all()) == 1
        assert {a.status for a in db.scalars(select(PendingAction).where(PendingAction.assignee_user_id == w["ta"].id))} == {"approved"}


def test_drafted_homework_is_checked_too(monkeypatch) -> None:
    monkeypatch.setattr(copilot, "call_model", lambda *a, **k: '{"themes": ["sleep"], "client_reported": ["poor sleep"], "homework": "Take melatonin 5mg"}')
    with SessionLocal() as db, pytest.raises(copilot.CopilotError):
        copilot.structure_notes(db, TherapySession(raw_notes="Discussed sleep."), max_tokens=200)
