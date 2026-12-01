"""Shared Redis connection. Redis backs rate limits, budgets and the job queue (docs/adr/0002).
Nothing safety-critical depends on it: the crisis path and manual workflows never call Redis."""
from __future__ import annotations

import logging
import os
from typing import Any

import redis

log = logging.getLogger(__name__)
_client: redis.Redis | None = None
_client_url: str | None = None


def redis_url() -> str:
    return os.getenv("REDIS_URL", "")


def get_redis() -> Any:  # redis-py's stubs type every reply as "Awaitable | value"; callers here are all synchronous
    """A client for REDIS_URL, or None when Redis is not configured. Short timeouts so an outage cannot stall requests."""
    global _client, _client_url
    url = redis_url()
    if not url:
        return None
    if _client is None or _client_url != url:
        _client = redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1, health_check_interval=30)
        _client_url = url
    return _client


def redis_status() -> str:
    """'ok' | 'down' | 'disabled'. Never raises."""
    client = get_redis()
    if client is None:
        return "disabled"
    try:
        return "ok" if client.ping() else "down"
    except redis.RedisError:
        log.warning("redis unavailable")
        return "down"
