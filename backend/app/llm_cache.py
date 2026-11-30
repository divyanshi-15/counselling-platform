"""Response cache for model calls, in Redis (docs/adr/0002).

Only non-clinical agents (launch, practice pages, claims checks) are cached in production. Clinical agents (copilot,
monitor, brain dump, journeys) put client notes in their prompts and clinical text in their replies, so their replies are
cached only when APP_ENV=development, for fast local iteration. Set LLM_CACHE=0 to turn the cache off (the test suite does).
Prompts are never stored: keys are hashes, values are the reply text."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any

import redis

from backend.app.redis_client import get_redis

log = logging.getLogger(__name__)
PREFIX = "llm:cache:"
TTL_NON_CLINICAL = 7 * 24 * 3600
TTL_DEV_CLINICAL = 24 * 3600


def _client(clinical: bool) -> redis.Redis | None:
    env = os.getenv("APP_ENV", "development")
    if os.getenv("LLM_CACHE", "1") == "0":
        return None
    if clinical and env != "development":
        return None
    return get_redis()


def _key(model: str, prompt: str) -> str:
    return PREFIX + hashlib.sha256(f"{model}\0{prompt}".encode()).hexdigest()


def get(model: str, prompt: str, *, clinical: bool = False) -> dict[str, Any] | None:
    client = _client(clinical)
    if client is None:
        return None
    try:
        raw = client.get(_key(model, prompt))
        return json.loads(raw) if raw else None
    except (redis.RedisError, ValueError):
        return None


def put(model: str, prompt: str, payload: dict[str, Any], *, clinical: bool = False) -> None:
    client = _client(clinical)
    if client is None:
        return
    try:
        client.set(_key(model, prompt), json.dumps(payload), ex=TTL_DEV_CLINICAL if clinical else TTL_NON_CLINICAL)
    except redis.RedisError:
        log.warning("llm cache: could not write")


def reset() -> None:
    """Clear all cached replies (tests)."""
    client = get_redis()
    if client is not None:
        try:
            for key in client.scan_iter(match=f"{PREFIX}*", count=500):
                client.delete(key)
        except redis.RedisError:
            pass
