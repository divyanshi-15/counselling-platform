"""Invariant: logs never contain client data. Requests carrying synthetic personal and clinical text go through the real
endpoints; everything logged is captured twice: raw (to prove the code does not log bodies at all) and through the
redacting formatter (the safety net). Neither may contain any of it."""
from __future__ import annotations

import io
import json
import logging
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.db import SessionLocal
from backend.app.logging_config import JsonFormatter, RedactingFilter
from backend.app.main import app
from backend.app.models import Booking

PHI = ["Rahul Sharma", "rahul.sharma@example.com", "98765 43210", "9876543210", "panic at the office", "my father's illness",
       "I want to end my life", "लोग मुझे नहीं समझते", "Dr Hidden Therapist"]


class Raw(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records: list[str] = []

    def emit(self, record):
        self.records.append(record.getMessage() + " " + json.dumps({k: str(v) for k, v in record.__dict__.items() if k != "args"}))


@pytest.fixture
def logs():
    raw, stream = Raw(), io.StringIO()
    formatted = logging.StreamHandler(stream)
    formatted.addFilter(RedactingFilter())
    formatted.setFormatter(JsonFormatter())
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(raw)
    root.addHandler(formatted)
    root.setLevel(logging.DEBUG)
    yield raw, stream
    root.removeHandler(raw)
    root.removeHandler(formatted)
    root.setLevel(old_level)


@pytest.fixture(scope="module")
def web():
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def key() -> dict[str, str]:
    return {"Idempotency-Key": uuid4().hex}


def request_lines(stream) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.startswith("{")]


def test_no_endpoint_logs_the_text_it_receives(web, tokens, ids, logs) -> None:
    raw, stream = logs
    with SessionLocal() as db:
        booking = db.scalars(select(Booking).where(Booking.client_id == ids["client"])).first()
    note = "Rahul Sharma, panic at the office, my father's illness. Call 98765 43210 or rahul.sharma@example.com"
    web.post("/client/journal", headers=tokens["client"] | key(), json={"text": note})
    web.post("/client/journal", headers=tokens["client"] | key(), json={"text": "I want to end my life, लोग मुझे नहीं समझते"})
    web.post("/client/brain-dump", headers=tokens["client"] | key(), json={"text": note})
    web.put("/client/mood", headers=tokens["client"], json={"mood": 3, "sleep_hours": 6, "note": note})
    web.put(f"/bookings/{booking.id}/session-notes", headers=tokens["therapist"], json={"raw_notes": note + " Dr Hidden Therapist", "source": "typed"})
    web.post("/contact", headers=key(), json={"name": "Rahul Sharma", "email": "rahul.sharma@example.com", "message": note})
    web.post("/practices/contact", json={"name": "Rahul Sharma", "email": "rahul.sharma@example.com", "practice": "P", "message": note})
    web.post("/auth/login", json={"email": "rahul.sharma@example.com", "password": "9876543210"})
    web.get("/directory?city=Rahul%20Sharma&q=panic%20at%20the%20office")
    web.get("/therapists/public?city=Rahul%20Sharma&specialisation=my%20father%27s%20illness")
    assert raw.records and stream.getvalue(), "the requests should have produced log lines (otherwise this test proves nothing)"
    for private in PHI:
        assert not any(private in r for r in raw.records), f"'{private}' reached a log record"
        assert private not in stream.getvalue(), f"'{private}' reached the formatted output"


def test_request_line_has_ids_and_route_template_but_no_query_or_body(web, tokens, ids, logs) -> None:
    _, stream = logs
    token = tokens["therapist"]
    resp = web.get(f"/clients/{ids['client']}/mood-trend?secret=Rahul%20Sharma", headers=token | {"X-Request-ID": "trace-abcdef123456"})
    assert resp.headers["X-Request-ID"] == "trace-abcdef123456"
    line = next(entry for entry in request_lines(stream) if entry.get("msg") == "request")
    assert line["request_id"] == "trace-abcdef123456" and line["method"] == "GET" and line["status"] == resp.status_code
    assert line["route"] == "/clients/{client_id}/mood-trend"  # the template, not the raw path with the client's id
    assert line["role"] == "therapist" and isinstance(line["user_id"], int) and line["duration_ms"] >= 0
    assert "Rahul" not in stream.getvalue() and "Sharma" not in stream.getvalue()


def test_a_bad_request_id_is_replaced_and_anonymous_requests_have_no_user(web, logs) -> None:
    _, stream = logs
    resp = web.get("/health", headers={"X-Request-ID": "x\nforged-line"})
    rid = resp.headers["X-Request-ID"]
    assert rid != "x\nforged-line" and len(rid) == 32
    line = next(entry for entry in request_lines(stream) if entry.get("msg") == "request")
    assert line["request_id"] == rid and "user_id" not in line and line["route"] == "/health"


def test_an_unhandled_error_is_logged_without_its_message_data(web, logs) -> None:
    _, stream = logs

    def boom():
        raise ValueError("lookup failed for rahul.sharma@example.com, phone 98765 43210, note: panic at the office")

    app.add_api_route("/__boom", boom, methods=["GET"])
    try:
        resp = web.get("/__boom")
    finally:
        app.router.routes.pop()
    assert resp.status_code == 500
    out = stream.getvalue()
    error = next(entry for entry in request_lines(stream) if entry.get("msg") == "unhandled error")
    assert error["exc_type"] == "ValueError" and error["exc_frames"]
    for private in ("rahul.sharma", "98765", "panic at the office"):
        assert private not in out
