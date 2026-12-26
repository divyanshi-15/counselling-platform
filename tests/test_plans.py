"""Plans: off by default, never in the way of care, and only an admin turns a payment into a plan."""
from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from test_programmes import _terms
from test_regressions import _book, _user, web, world  # noqa: F401

from backend.app import plans
from backend.app.db import SessionLocal
from backend.app.models import Notification, PracticePlan, User


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("SAARTHI_UPI_ID", "saarthi@bank")


@pytest.fixture
def admin():
    who = _user("admin")
    yield who
    with SessionLocal() as db:
        db.execute(delete(User).where(User.id == who[0]))
        db.commit()


def _set(world, **values) -> None:
    with SessionLocal() as db:
        row = plans._row(db, world["practice"])
        for k, v in values.items():
            setattr(row, k, v)
        db.commit()


def _look(world) -> dict:
    return web.get(f"/owner/practices/{world['practice']}/plan", headers=world["owner"]).json()


def _pay(world, plan="practice", months=1, reference=None):
    return web.post(f"/owner/practices/{world['practice']}/plan", json={"plan": plan, "months": months, "reference": reference or uuid4().hex[:12]}, headers=world["owner"])


def _invite(world):
    return web.post(f"/owner/practices/{world['practice']}/invites", json={"email": f"{uuid4().hex}@example.com"}, headers={**world["owner"], "Idempotency-Key": uuid4().hex})


def _company(world):
    return web.post(f"/owner/practices/{world['practice']}/programmes", json=_terms(), headers=world["owner"])


def test_without_a_upi_id_nothing_is_limited_and_no_price_is_shown(world, monkeypatch) -> None:
    monkeypatch.delenv("SAARTHI_UPI_ID", raising=False)
    assert web.get("/plans").json() == {"on": False, "trial_days": 30, "plans": []}
    assert _look(world)["on"] is False and _pay(world).status_code == 409
    assert _invite(world).status_code == 201 and _company(world).status_code == 200


def test_after_the_trial_only_growing_waits(world, on) -> None:
    assert _look(world)["trial_until"] == (plans._today() + timedelta(days=30)).isoformat()
    assert _invite(world).status_code == 201 and _company(world).status_code == 200
    _set(world, trial_until=plans._today() - timedelta(days=1))
    assert _look(world)["plan"] == "starter"
    assert _invite(world).status_code == 402 and _company(world).status_code == 402
    assert web.put(f"/owner/practices/{world['practice']}/domain", json={"domain": "mypractice.in"}, headers=world["owner"]).status_code == 402
    assert _book(world).status_code == 200  # clients and therapists notice nothing
    assert web.get(f"/owner/practices/{world['practice']}/programmes", headers=world["owner"]).status_code == 200
    _set(world, plan="practice", paid_until=plans._today() - timedelta(days=7))
    assert _look(world)["plan"] == "practice"  # a week to pay late
    _set(world, paid_until=plans._today() - timedelta(days=8))
    assert _look(world)["plan"] == "starter"


def test_a_payment_counts_once_an_admin_has_seen_the_money(world, on, admin) -> None:
    _set(world, trial_until=plans._today() - timedelta(days=1))
    said = _pay(world, "clinic", 12, "utr000111" + str(world["practice"])).json()
    assert said["plan"] == "starter" and said["payments"][0]["status"] == "waiting" and said["payments"][0]["amount"] == 3_999_000
    assert _pay(world).status_code == 409  # one at a time
    one = next(i for i in web.get("/admin/plan-payments", headers=admin[1]).json()["items"] if i["id"] == said["payments"][0]["id"])
    for who in ("owner", "client", "therapist"):
        assert web.get("/admin/plan-payments", headers=world[who]).status_code == 403
        assert web.post(f"/admin/plan-payments/{one['id']}", json={"arrived": True}, headers=world[who]).status_code == 403
    assert web.post(f"/admin/plan-payments/{one['id']}", json={"arrived": True}, headers=admin[1]).status_code == 200
    assert web.post(f"/admin/plan-payments/{one['id']}", json={"arrived": True}, headers=admin[1]).status_code == 409
    now = _look(world)
    assert now["plan"] == "clinic" and now["paid_until"] == plans._add_months(plans._today(), 12).isoformat()
    assert _company(world).status_code == 200
    assert _pay(world, reference="UTR000111" + str(world["practice"])).status_code == 409  # the same transfer twice
    declined = _pay(world).json()["payments"][0]
    web.post(f"/admin/plan-payments/{declined['id']}", json={"arrived": False}, headers=admin[1])
    assert _look(world)["paid_until"] == now["paid_until"]
    with SessionLocal() as db:
        kinds = set(db.scalars(select(Notification.kind).where(Notification.user_id.in_([admin[0], world["ids"]["owner"]]))))
    assert {"plan_payment", "plan_started", "plan_declined"} <= kinds


def test_only_the_owner_sees_the_plan(world, on) -> None:
    other = _user("practice_owner")
    try:
        for who in (world["client"], world["therapist"], other[1]):
            for r in (web.get(f"/owner/practices/{world['practice']}/plan", headers=who), web.get(f"/owner/practices/{world['practice']}/plan/pay?plan=clinic&months=1", headers=who),
                      web.post(f"/owner/practices/{world['practice']}/plan", json={"plan": "clinic", "months": 1, "reference": "ABCD1234"}, headers=who)):
                assert r.status_code == 403
        link = web.get(f"/owner/practices/{world['practice']}/plan/pay?plan=clinic&months=12", headers=world["owner"]).json()
        assert link["amount"] == 3_999_000 and "am=39990.00" in link["upi_link"] and "pa=saarthi@bank" in link["upi_link"]
    finally:
        with SessionLocal() as db:
            db.execute(delete(User).where(User.id == other[0]))
            db.commit()


@pytest.mark.parametrize("plan,trial,paid,buy,expected", [
    ("starter", date(2026, 1, 1), None, "practice", date(2027, 2, 28)),
    ("starter", date(2027, 2, 10), None, "practice", date(2027, 3, 10)),  # ten days of trial left
    ("practice", date(2026, 1, 1), date(2027, 2, 10), "practice", date(2027, 3, 10)),
    ("practice", date(2026, 1, 1), date(2027, 2, 10), "clinic", date(2027, 3, 3)),  # ten days of Practice are worth three of Clinic
    ("practice", date(2026, 1, 1), date(2027, 1, 1), "practice", date(2027, 2, 28)),
])
def test_days_already_paid_for_are_kept(plan, trial, paid, buy, expected) -> None:
    row = PracticePlan(practice_id=1, plan=plan, trial_until=trial, paid_until=paid)
    assert plans.extend(row, buy, 1, date(2027, 1, 31)) == expected


def test_the_owner_is_told_a_week_before(world, on) -> None:
    _set(world, plan="practice", paid_until=plans._today() + timedelta(days=7))
    assert plans.remind_ending() >= 1
    with SessionLocal() as db:
        assert db.scalar(select(Notification.id).where(Notification.user_id == world["ids"]["owner"], Notification.kind == "plan_ending"))
