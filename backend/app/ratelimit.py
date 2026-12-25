"""Sliding-window rate limits shared across API processes through Redis (docs/adr/0002).

A request is counted against every scope the limiter declares: the client IP, the signed-in user (taken from the
token, no database lookup) and the practice (a `practice_id` path parameter). If any scope is over its limit the
request gets 429. When Redis is not configured or unreachable the limiter falls back to per-process counters, so an
outage never blocks a request and never touches the safety path."""
from __future__ import annotations

import hashlib
import ipaddress
import logging
import os
import time
import uuid
from collections import defaultdict, deque
from typing import Any

import redis
from fastapi import HTTPException, Request

from backend.app.redis_client import get_redis

log = logging.getLogger(__name__)
PREFIX = "rl:"

# Atomic sliding window on a sorted set, timed by the Redis server clock so processes cannot disagree.
_LUA = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local window = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, now - window)
if redis.call('ZCARD', KEYS[1]) >= limit then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  return {0, tonumber(oldest[2]) + window - now}
end
redis.call('ZADD', KEYS[1], now, ARGV[3])
redis.call('PEXPIRE', KEYS[1], window)
return {1, 0}
"""

_local: dict[str, deque[float]] = defaultdict(deque)
_fallback_logged = False


def client_ip(request: Request) -> str:
    """One connection. A home or phone line gets a whole block of IPv6 addresses, so the block counts, not the address."""
    raw = _address(request)
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return raw
    if isinstance(ip, ipaddress.IPv6Address):
        return str(ip.ipv4_mapped) if ip.ipv4_mapped else str(ipaddress.ip_network((ip, 64), strict=False).network_address)
    return raw


def _address(request: Request) -> str:
    # X-Forwarded-For is only trusted when the API sits behind Caddy alone (TRUST_PROXY=1).
    if os.getenv("TRUST_PROXY") == "1":
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def _user_key(request: Request) -> str | None:
    """Stable, non-identifying key for the caller's token subject. Invalid or missing tokens have no user scope;
    the auth dependency rejects them separately."""
    from backend.app.auth import decode_access_token

    token = request.cookies.get("access_token")
    if not token and request.headers.get("authorization", "").lower().startswith("bearer "):
        token = request.headers["authorization"][7:]
    if not token:
        return None
    try:
        subject = str(decode_access_token(token)["sub"])
    except Exception:
        return None
    return hashlib.sha256(subject.encode()).hexdigest()[:16]


def _scopes(request: Request, scopes: dict[str, int]) -> list[tuple[str, str, int]]:
    out: list[tuple[str, str, int]] = []
    for scope, multiplier in scopes.items():
        if scope == "ip":
            out.append((scope, client_ip(request), multiplier))
        elif scope == "user" and (u := _user_key(request)):
            out.append((scope, u, multiplier))
        elif scope == "practice" and (p := request.path_params.get("practice_id")) is not None:
            out.append((scope, str(p), multiplier))
    return out


def _hit_redis(client: Any, key: str, window_ms: int, limit: int) -> int:
    """0 when allowed, otherwise the milliseconds until a slot frees up."""
    allowed, retry_ms = client.eval(_LUA, 1, key, window_ms, limit, uuid.uuid4().hex)
    return 0 if allowed else max(int(retry_ms), 1)


def _hit_local(key: str, window_ms: int, limit: int) -> int:
    now = time.monotonic() * 1000
    hits = _local[key]
    while hits and now - hits[0] > window_ms:
        hits.popleft()
    if len(hits) >= limit:
        return max(int(hits[0] + window_ms - now), 1)
    hits.append(now)
    return 0


def _hit(key: str, window_ms: int, limit: int) -> int:
    global _fallback_logged
    client = get_redis()
    if client is not None:
        try:
            result = _hit_redis(client, key, window_ms, limit)
            _fallback_logged = False
            return result
        except redis.RedisError:
            if not _fallback_logged:
                log.warning("rate limiter: Redis unavailable, using per-process limits")
                _fallback_logged = True
    return _hit_local(key, window_ms, limit)


def rate_limit(bucket: str, env_var: str, default: int, window_seconds: int = 60, scopes: dict[str, int] | None = None):
    """`scopes` maps a scope name (ip, user, practice) to a multiplier of the base limit. Default: per IP only."""
    declared = scopes or {"ip": 1}

    def dependency(request: Request) -> None:
        base = int(os.getenv(env_var, str(default)))
        retry_ms = 0
        for scope, ident, multiplier in _scopes(request, declared):
            retry_ms = max(retry_ms, _hit(f"{PREFIX}{bucket}:{scope}:{ident}", window_seconds * 1000, base * multiplier))
        if retry_ms:
            raise HTTPException(status_code=429, detail="Too many requests. Please wait a minute and try again.",
                                headers={"Retry-After": str(max(1, -(-retry_ms // 1000)))})

    return dependency


def hits(bucket: str, ident: str, window_seconds: int) -> int:
    """How many events were counted lately, without adding one."""
    key, client = f"{PREFIX}{bucket}:id:{ident}", get_redis()
    if client is not None:
        try:
            now, micros = client.time()
            return int(client.zcount(key, (now - window_seconds) * 1000 + micros // 1000, "+inf"))
        except redis.RedisError:
            pass
    since = time.monotonic() * 1000 - window_seconds * 1000
    return sum(1 for at in _local[key] if at > since)


def count_hit(bucket: str, ident: str, limit: int, window_seconds: int) -> bool:
    """Count one event for an arbitrary identity (such as a hashed email). False when it is over the limit."""
    return _hit(f"{PREFIX}{bucket}:id:{ident}", window_seconds * 1000, limit) == 0


def within_limit(limiter, request: Request) -> bool:
    """Apply a limiter dependency without raising: False when it says 429."""
    try:
        limiter(request)
        return True
    except HTTPException as exc:
        if exc.status_code == 429:
            return False
        raise


PER_USER = {"ip": 1, "user": 1}
PER_PERSON = {"ip": 5, "user": 1}  # signed-in pages: several people share one address at a clinic, a college or on mobile data
PER_PRACTICE = {"ip": 1, "user": 1, "practice": 3}

client_rate_limit = rate_limit("client", "RATE_LIMIT_CLIENT_PER_MIN", 60, scopes=PER_PERSON)
invite_rate_limit = rate_limit("invite", "RATE_LIMIT_INVITE_PER_MIN", 60, scopes=PER_USER)  # open without signing in, so it stays strict
login_rate_limit = rate_limit("login", "RATE_LIMIT_LOGIN_PER_MIN", 30)
account_rate_limit = rate_limit("account", "RATE_LIMIT_ACCOUNT_PER_HOUR", 40, window_seconds=3600)
contact_rate_limit = rate_limit("contact", "RATE_LIMIT_CONTACT_PER_MIN", 5)


def reset() -> None:
    """Clear all counters (tests)."""
    _local.clear()
    client = get_redis()
    if client is not None:
        try:
            for key in client.scan_iter(match=f"{PREFIX}*", count=500):
                client.delete(key)
        except redis.RedisError:
            pass
