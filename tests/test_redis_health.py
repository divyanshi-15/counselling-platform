import os

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app

client = TestClient(app)


@pytest.mark.skipif(not os.getenv("REDIS_URL"), reason="REDIS_URL not configured (compose and CI set it)")
def test_health_reports_redis_ok_when_reachable() -> None:
    body = client.get("/health").json()
    assert body["redis"] == "ok" and body["status"] == "ok"


def test_health_stays_up_when_redis_is_down(monkeypatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")  # nothing listens here
    resp = client.get("/health")
    assert resp.status_code == 200 and resp.json()["redis"] == "down" and resp.json()["status"] == "ok"


def test_health_reports_disabled_without_redis_url(monkeypatch) -> None:
    monkeypatch.setenv("REDIS_URL", "")
    assert client.get("/health").json()["redis"] == "disabled"
