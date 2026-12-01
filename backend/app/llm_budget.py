"""Daily LLM token budgets per practice, with a global ceiling (docs/adr/0002).

Postgres (`llm_usage`) is the source of truth; Redis holds per-day counters as a fast cache that is re-seeded from
Postgres whenever a key is missing, so a Redis restart cannot reset a budget. If Redis is down the check reads
Postgres directly. If both fail the answer is "over budget": AI turns off, manual workflows and the safety path do not.
Only counts are stored, never prompts or replies."""
from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

import redis
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.db import SessionLocal
from backend.app.models import LlmUsage, TherapistProfile
from backend.app.redis_client import get_redis

log = logging.getLogger(__name__)
COUNTER_TTL_SECONDS = 2 * 24 * 3600


@dataclass(frozen=True)
class LlmScope:
    practice_id: int | None = None
    user_id: int | None = None
    agent: str = "unscoped"


_scope: ContextVar[LlmScope] = ContextVar("llm_scope", default=LlmScope())


@contextmanager
def llm_scope(*, practice_id: int | None, agent: str, user_id: int | None = None) -> Iterator[None]:
    """Attribute every model call made inside the block to a practice and agent."""
    token = _scope.set(LlmScope(practice_id, user_id, agent))
    try:
        yield
    finally:
        _scope.reset(token)


def current_scope() -> LlmScope:
    return _scope.get()


def practice_of_therapist(db: Session, user_id: int) -> int | None:
    return db.scalar(select(TherapistProfile.practice_id).where(TherapistProfile.user_id == user_id))


def practice_budget() -> int:
    return int(os.getenv("LLM_DAILY_TOKEN_BUDGET_PRACTICE", "50000"))


def global_budget() -> int:
    return int(os.getenv("LLM_DAILY_TOKEN_BUDGET_GLOBAL", "500000"))


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _key(day: str, practice_id: int | None) -> str:
    return f"llm:tok:{day}:{'all' if practice_id is None else f'p{practice_id}'}"


def _db_total(day: str, practice_id: int | None) -> int:
    with SessionLocal() as db:
        q = select(func.coalesce(func.sum(LlmUsage.tokens_in + LlmUsage.tokens_out), 0)).where(LlmUsage.day == date.fromisoformat(day))
        if practice_id is not None:
            q = q.where(LlmUsage.practice_id == practice_id)
        return int(db.scalar(q) or 0)


def _used(client: Any, day: str, practice_id: int | None) -> int:
    if client is not None:
        try:
            key = _key(day, practice_id)
            value = client.get(key)
            if value is None:
                client.set(key, _db_total(day, practice_id), ex=COUNTER_TTL_SECONDS, nx=True)
                value = client.get(key)
            return int(value or 0)
        except redis.RedisError:
            log.warning("llm budget: Redis unavailable, reading Postgres")
    return _db_total(day, practice_id)


def usage_today(practice_id: int | None = None) -> int:
    return _used(get_redis(), _today(), practice_id)


def budget_exceeded() -> bool:
    """True when the current scope's practice, or the whole platform, has spent today's budget (or usage cannot be read)."""
    scope, day, client = current_scope(), _today(), get_redis()
    try:
        if _used(client, day, None) >= global_budget():
            return True
        if scope.practice_id is not None and _used(client, day, scope.practice_id) >= practice_budget():
            return True
        return False
    except Exception:
        log.exception("llm budget unreadable; treating AI as unavailable")
        return True


def _cost(tokens_in: int, tokens_out: int) -> float | None:
    try:
        price_in = float(os.getenv("LLM_PRICE_IN_PER_MTOK") or os.getenv("LAUNCH_PRICE_IN_PER_MTOK") or "")
        price_out = float(os.getenv("LLM_PRICE_OUT_PER_MTOK") or os.getenv("LAUNCH_PRICE_OUT_PER_MTOK") or "")
    except ValueError:
        return None
    return (tokens_in * price_in + tokens_out * price_out) / 1_000_000


_BUMP = "if redis.call('EXISTS', KEYS[1]) == 1 then redis.call('INCRBY', KEYS[1], ARGV[1]) end return 1"


def record_usage(tokens_in: int, tokens_out: int, *, model: str) -> None:
    """Count one model call against the current scope. Never raises: a failed write must not fail a good AI reply."""
    tokens_in, tokens_out = max(int(tokens_in), 0), max(int(tokens_out), 0)
    scope, day = current_scope(), _today()
    practice_id = scope.practice_id or 0
    cost = _cost(tokens_in, tokens_out)
    try:
        with SessionLocal() as db:
            stmt = insert(LlmUsage).values(day=date.fromisoformat(day), practice_id=practice_id, agent=scope.agent[:32], model=model[:64], calls=1,
                                           tokens_in=tokens_in, tokens_out=tokens_out, cost_usd=cost)
            db.execute(stmt.on_conflict_do_update(
                constraint="uq_llm_usage_day_practice_agent_model",
                set_={"calls": LlmUsage.calls + 1, "tokens_in": LlmUsage.tokens_in + tokens_in,
                      "tokens_out": LlmUsage.tokens_out + tokens_out,
                      "cost_usd": func.coalesce(LlmUsage.cost_usd, 0) + (cost or 0) if cost is not None else LlmUsage.cost_usd}))
            db.commit()
    except Exception:
        log.exception("could not record LLM usage")
        return
    client = get_redis()
    if client is not None:
        try:  # only bump counters that already exist; a missing key is re-seeded from Postgres on its next read
            for k in {_key(day, None), _key(day, scope.practice_id)} if scope.practice_id else {_key(day, None)}:
                client.eval(_BUMP, 1, k, tokens_in + tokens_out)
        except redis.RedisError:
            log.warning("llm budget: could not update Redis counters")
