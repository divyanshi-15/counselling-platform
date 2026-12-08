import io
import json
import logging

import pytest
from sqlalchemy.exc import ProgrammingError

from backend.app import logging_config as lc


def emit(message="hello", *args, level=logging.INFO, exc: BaseException | None = None, **extra) -> dict:
    """Log through the real filter and formatter and return the JSON line."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(lc.RedactingFilter())
    handler.setFormatter(lc.JsonFormatter())
    logger = logging.getLogger(f"test.{id(stream)}")
    logger.propagate, logger.level = False, logging.DEBUG
    logger.addHandler(handler)
    if exc is not None:
        try:
            raise exc
        except BaseException:
            logger.exception(message, *args, extra=extra)
    else:
        logger.log(level, message, *args, extra=extra)
    return json.loads(stream.getvalue().strip())


def test_a_line_is_one_json_object_with_context() -> None:
    token = lc.start_context(request_id="req-12345678")
    try:
        lc.bind(user_id=7, role="therapist", practice_id=3, nothing=None)
        line = emit("saved %s", 42, route="/x/{id}", status=200)
    finally:
        lc.end_context(token)
    assert line["msg"] == "saved 42" and line["level"] == "INFO" and line["logger"].startswith("test.")
    assert (line["request_id"], line["user_id"], line["role"], line["practice_id"]) == ("req-12345678", 7, "therapist", 3)
    assert line["route"] == "/x/{id}" and line["status"] == 200 and "nothing" not in line and line["ts"].endswith("+00:00")


@pytest.mark.parametrize("raw,leaked", [
    ("contact rahul.sharma@example.com now", "rahul.sharma"),
    ("call +91 98765 43210 today", "98765"),
    ("call 98765-43210 today", "43210"),
    ("number +44 20 7946 0958 listed", "7946"),
    ("Authorization: Bearer abc.def.ghi-jkl", "abc.def"),
    ("token=Zm9vYmFy&x=1", "Zm9vYmFy"),
    ("password: hunter2hunter2", "hunter2"),
    ("link /invitation#token=" + "A" * 43, "A" * 43),
    ("jwt eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJhQGIuY29tIn0.sig-nature-part", "eyJhbGci"),
    ("key " + "f" * 64, "f" * 64),
])
def test_secrets_and_contact_details_are_scrubbed_from_messages(raw, leaked) -> None:
    assert leaked not in emit(raw)["msg"]


@pytest.mark.parametrize("harmless", ["job 12345 took 1796728263 ms", "run 3f2a9c1e5b7d4e8f9a0b1c2d3e4f5a6b done", "slot 2031-01-01T10:00:00+00:00"])
def test_ordinary_identifiers_are_left_alone(harmless) -> None:
    assert emit(harmless)["msg"] == harmless


def test_fields_named_like_personal_content_are_blanked() -> None:
    line = emit("x", full_name="n", text="I feel low", raw_notes="notes", email="a@example.com", Message="hi", note="n", client_id=9)
    assert [line[k] for k in ("text", "raw_notes", "email", "Message", "note")] == ["[redacted]"] * 5
    assert line["client_id"] == 9


def test_exceptions_keep_their_type_and_place_but_not_their_data() -> None:
    err = ProgrammingError("INSERT INTO journal_entries (text) VALUES (%(t)s)", {"t": "I feel hopeless, call me on 9876543210"},
                           Exception('new row violates row-level security policy for table "journal_entries"'))
    line = emit("boom", exc=err)
    blob = json.dumps(line)
    assert line["exc_type"] == "ProgrammingError" and line["exc_frames"]
    for private in ("hopeless", "9876543210", "INSERT INTO", "parameters"):
        assert private not in blob
    plain = emit("boom", exc=ValueError("could not reach asha.rao@example.com on +91 98765 43210, said: panic at the office"))
    assert "exc_message" not in plain and plain["exc_type"] == "ValueError"
    for private in ("asha.rao", "98765", "panic at the office"):
        assert private not in json.dumps(plain)


def test_database_errors_report_their_sqlstate() -> None:
    class Orig(Exception):
        sqlstate = "42501"

    assert emit("denied", exc=ProgrammingError("stmt", {}, Orig("secret")))["sqlstate"] == "42501"


def test_the_formatter_scrubs_even_without_the_filter() -> None:
    record = logging.LogRecord("n", logging.INFO, "f", 1, "mail me at a.b@example.com", (), None)
    assert "a.b@example.com" not in lc.JsonFormatter().format(record)


def test_configure_logging_is_idempotent(monkeypatch) -> None:
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        lc.configure_logging()
        lc.configure_logging()
        assert sum(1 for h in root.handlers if getattr(h, "_saarthi", False)) <= 1
    finally:
        root.handlers = before
