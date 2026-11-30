import os
from unittest.mock import MagicMock, patch

import pytest
import redis
from sqlalchemy import delete, select

from backend.app import llm_budget, llm_cache
from backend.app.agents import copilot
from backend.app.db import SessionLocal
from backend.app.llm_budget import llm_scope
from backend.app.models import LlmUsage
from backend.app.redis_client import get_redis

needs_redis = pytest.mark.skipif(not os.getenv("REDIS_URL"), reason="REDIS_URL not configured (compose and CI set it)")
P_A, P_B, P_C = 910001, 910002, 910003


def _clean() -> None:
    with SessionLocal() as db:
        db.execute(delete(LlmUsage))
        db.commit()
    client = get_redis()
    if client is not None:
        try:
            for key in client.scan_iter(match="llm:tok:*"):
                client.delete(key)
        except redis.RedisError:
            pass  # a test that points REDIS_URL at a dead port; stale counters are cleared by the next test's setup


@pytest.fixture(autouse=True)
def clean_usage(monkeypatch):
    monkeypatch.setenv("LLM_DAILY_TOKEN_BUDGET_PRACTICE", "1000")
    monkeypatch.setenv("LLM_DAILY_TOKEN_BUDGET_GLOBAL", "100000")
    _clean()
    yield
    _clean()


def spend(practice_id, tokens_in, tokens_out=0, agent="copilot"):
    with llm_scope(practice_id=practice_id, agent=agent):
        llm_budget.record_usage(tokens_in, tokens_out, model="m")


def over(practice_id) -> bool:
    with llm_scope(practice_id=practice_id, agent="copilot"):
        return llm_budget.budget_exceeded()


def test_budget_is_per_practice() -> None:
    spend(P_A, 600, 400)  # exactly the 1000-token allowance
    assert over(P_A) is True
    assert over(P_B) is False
    assert llm_budget.budget_exceeded() is False  # no practice scope: only the global ceiling applies


def test_global_ceiling_applies_to_everyone(monkeypatch) -> None:
    monkeypatch.setenv("LLM_DAILY_TOKEN_BUDGET_GLOBAL", "1500")
    spend(P_A, 800)
    spend(P_B, 800)
    assert over(P_C) is True and llm_budget.budget_exceeded() is True


def test_usage_is_aggregated_and_holds_no_text() -> None:
    spend(P_A, 10, 5)
    spend(P_A, 20, 7)
    with SessionLocal() as db:
        (row,) = db.scalars(select(LlmUsage)).all()
    assert (row.calls, row.tokens_in, row.tokens_out, row.practice_id, row.agent) == (2, 30, 12, P_A, "copilot")
    assert {c.name for c in LlmUsage.__table__.columns} == {"id", "day", "practice_id", "agent", "model", "calls", "tokens_in", "tokens_out", "cost_usd"}


@needs_redis
def test_budget_survives_a_redis_restart() -> None:
    spend(P_A, 1200)
    assert over(P_A) is True
    for key in get_redis().scan_iter(match="llm:tok:*"):  # what a Redis restart without persistence does
        get_redis().delete(key)
    assert over(P_A) is True  # re-seeded from Postgres, not reset to zero
    spend(P_B, 100)
    assert llm_budget.usage_today(P_B) == 100  # counters keep following new usage after the re-seed


def test_redis_outage_falls_back_to_postgres(monkeypatch) -> None:
    spend(P_A, 1200)
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")  # nothing listens here
    assert over(P_A) is True and over(P_B) is False
    spend(P_B, 1500)  # recording still works
    assert over(P_B) is True


def test_unreadable_budget_turns_ai_off(monkeypatch) -> None:
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setattr(llm_budget, "_db_total", lambda *a: (_ for _ in ()).throw(RuntimeError("db down")))
    assert over(P_A) is True


def test_recording_failure_never_raises(monkeypatch) -> None:
    monkeypatch.setattr(llm_budget, "SessionLocal", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    spend(P_A, 10)  # must not raise


def test_model_call_is_counted_against_the_scope(monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.delenv("FAKE_LLM", raising=False)
    response = MagicMock()
    response.json.return_value = {"content": [{"type": "text", "text": '{"ok": true}'}], "usage": {"input_tokens": 120, "output_tokens": 30}, "stop_reason": "end_turn"}
    with patch("backend.app.agents.copilot.httpx.post", return_value=response), llm_scope(practice_id=P_A, agent="copilot"):
        assert copilot.call_model("system", [("prompt", False)], max_tokens=50) is not None
    with SessionLocal() as db:
        (row,) = db.scalars(select(LlmUsage)).all()
    assert (row.practice_id, row.tokens_in, row.tokens_out) == (P_A, 120, 30)


@pytest.fixture
def cache_on(monkeypatch):
    monkeypatch.setenv("LLM_CACHE", "1")
    llm_cache.reset()
    yield
    llm_cache.reset()


@needs_redis
def test_non_clinical_replies_are_cached_in_redis(cache_on) -> None:
    assert llm_cache.get("m", "p") is None
    llm_cache.put("m", "p", {"text": "hello"})
    assert llm_cache.get("m", "p") == {"text": "hello"}
    assert llm_cache.get("m", "other prompt") is None
    keys = list(get_redis().scan_iter(match="llm:cache:*"))
    assert len(keys) == 1 and b"p" != keys[0] and "hello" not in keys[0].decode()  # hashed key, no prompt text


@needs_redis
@pytest.mark.parametrize("env,stored", [("production", False), ("test", False), ("development", True)])
def test_clinical_replies_are_cached_only_in_development(cache_on, monkeypatch, env, stored) -> None:
    monkeypatch.setenv("APP_ENV", env)
    monkeypatch.setenv("LLM_CACHE", "1")
    llm_cache.put("m", "clinical prompt", {"text": "summary of notes"}, clinical=True)
    assert (llm_cache.get("m", "clinical prompt", clinical=True) is not None) is stored


def test_cache_is_off_in_tests_by_default() -> None:
    llm_cache.put("m", "p", {"text": "x"})
    assert llm_cache.get("m", "p") is None


def test_cache_degrades_quietly_without_redis(cache_on, monkeypatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    llm_cache.put("m", "p", {"text": "x"})
    assert llm_cache.get("m", "p") is None
