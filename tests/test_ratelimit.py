import os

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from backend.app import ratelimit
from backend.app.auth import create_access_token

needs_redis = pytest.mark.skipif(not os.getenv("REDIS_URL"), reason="REDIS_URL not configured (compose and CI set it)")


def make_app(bucket: str, limit: int, scopes=None) -> TestClient:
    monkey_env = f"RL_TEST_{bucket.upper()}"
    os.environ[monkey_env] = str(limit)
    app = FastAPI()
    dep = ratelimit.rate_limit(bucket, monkey_env, limit, scopes=scopes)

    @app.get("/ping", dependencies=[Depends(dep)])
    def ping():
        return {"ok": True}

    @app.get("/practice/{practice_id}", dependencies=[Depends(dep)])
    def practice(practice_id: int):
        return {"ok": True}

    return TestClient(app)


def bearer(email: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(email, 'client')}"}


def hits(client, n, path="/ping", **headers):
    return [client.get(path, headers=headers).status_code for _ in range(n)]


@pytest.fixture(autouse=True)
def _proxy(monkeypatch):
    monkeypatch.setenv("TRUST_PROXY", "1")  # lets tests choose the client IP via X-Forwarded-For


def test_ip_limit_and_retry_after() -> None:
    c = make_app("ip", 3)
    assert hits(c, 3, **{"X-Forwarded-For": "10.0.0.1"}) == [200, 200, 200]
    blocked = c.get("/ping", headers={"X-Forwarded-For": "10.0.0.1"})
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) >= 1
    assert c.get("/ping", headers={"X-Forwarded-For": "10.0.0.2"}).status_code == 200  # another IP is unaffected


def test_user_limit_follows_the_user_across_ips_and_spares_others() -> None:
    c = make_app("user", 3, scopes=ratelimit.PER_USER)
    a = bearer("a@example.com")
    for i in range(3):
        assert c.get("/ping", headers=a | {"X-Forwarded-For": f"10.1.0.{i}"}).status_code == 200
    assert c.get("/ping", headers=a | {"X-Forwarded-For": "10.1.0.99"}).status_code == 429
    assert c.get("/ping", headers=bearer("b@example.com") | {"X-Forwarded-For": "10.1.0.200"}).status_code == 200


def test_people_sharing_one_address_do_not_block_each_other() -> None:
    c = make_app("person", 3, scopes=ratelimit.PER_PERSON)
    wifi = {"X-Forwarded-For": "10.2.0.1"}
    for name in "abcde":
        assert hits(c, 3, **bearer(f"{name}@example.com"), **wifi) == [200, 200, 200]
    assert hits(c, 1, **bearer("f@example.com"), **wifi) == [429]  # the address itself still has a ceiling


def test_practice_limit_is_shared_by_users_and_ips() -> None:
    c = make_app("practice", 2, scopes=ratelimit.PER_PRACTICE)  # per-practice allowance is 3x = 6
    codes = [c.get("/practice/7", headers=bearer(f"u{i}@example.com") | {"X-Forwarded-For": f"10.2.0.{i}"}).status_code
             for i in range(7)]
    assert codes == [200] * 6 + [429]
    assert c.get("/practice/8", headers=bearer("u9@example.com") | {"X-Forwarded-For": "10.2.0.50"}).status_code == 200


@needs_redis
def test_limit_is_shared_between_processes() -> None:
    # Two independent limiter instances stand in for two API processes: only Redis connects them.
    one, two = make_app("shared", 4), make_app("shared", 4)
    hdr = {"X-Forwarded-For": "10.3.0.1"}
    assert hits(one, 2, **hdr) == [200, 200] and hits(two, 2, **hdr) == [200, 200]
    assert one.get("/ping", headers=hdr).status_code == 429 and two.get("/ping", headers=hdr).status_code == 429


def test_redis_outage_falls_back_to_per_process_limits(monkeypatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")  # nothing listens here
    c = make_app("outage", 2)
    hdr = {"X-Forwarded-For": "10.4.0.1"}
    assert hits(c, 2, **hdr) == [200, 200]  # served, not failed
    assert c.get("/ping", headers=hdr).status_code == 429  # still limited locally


@needs_redis
def test_window_expires() -> None:
    import time

    ratelimit_window = ratelimit.rate_limit("expire", "RL_TEST_EXPIRE", 1, window_seconds=1)
    app = FastAPI()

    @app.get("/x", dependencies=[Depends(ratelimit_window)])
    def x():
        return {}

    t = TestClient(app)
    hdr = {"X-Forwarded-For": "10.5.0.1"}
    assert t.get("/x", headers=hdr).status_code == 200 and t.get("/x", headers=hdr).status_code == 429
    time.sleep(1.2)
    assert t.get("/x", headers=hdr).status_code == 200


def test_reset_clears_counters() -> None:
    c = make_app("reset", 1)
    hdr = {"X-Forwarded-For": "10.6.0.1"}
    assert c.get("/ping", headers=hdr).status_code == 200 and c.get("/ping", headers=hdr).status_code == 429
    ratelimit.reset()
    assert c.get("/ping", headers=hdr).status_code == 200
