"""Structured JSON logs that cannot carry client data (docs/adr/0005).

Rules: log identifiers and outcomes, never bodies. Every line is one JSON object with a request id (and the signed-in
user, role and practice once known). A redaction filter is the safety net behind that rule: it scrubs emails, phone
numbers, tokens and secrets from messages and fields, blanks fields whose names suggest personal or clinical content, and
reduces exceptions to their type, SQLSTATE and call frames (messages can quote data, and database errors quote bound parameters)."""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import traceback
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

# One mutable dict per request, shared with the worker threads that handle it (a ContextVar's value is copied into a
# thread, but the dict it points at is the same object, so the auth step can add the user later).
_context: ContextVar[dict[str, Any] | None] = ContextVar("log_context", default=None)


def log_context() -> dict[str, Any]:
    ctx = _context.get()
    return ctx if ctx is not None else {}


def start_context(**fields: Any) -> Any:
    return _context.set(dict(fields))


def end_context(token: Any) -> None:
    _context.reset(token)


def bind(**fields: Any) -> None:
    """Add fields (user, practice, job) to the current request or job's log context."""
    ctx = _context.get()
    if ctx is not None:
        ctx.update({k: v for k, v in fields.items() if v is not None})


# ---------- redaction ----------

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"), "[token]"),                 # JWT
    (re.compile(r"(?i)\bbearer\s+\S+"), "bearer [token]"),
    (re.compile(r"(?i)\b(token|key|secret|password|passwd|pwd|authorization)(=|:\s*)[^\s&,;]+"), r"\1\2[redacted]"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[email]"),
    (re.compile(r"(?<![\w.])(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)"), "[phone]"),                    # Indian mobile
    (re.compile(r"(?<![\w.])\+\d[\d\s().-]{7,}\d(?!\d)"), "[phone]"),                                      # international
    (re.compile(r"\b[A-Za-z0-9_-]{40,}\b"), "[secret]"),                                                   # long tokens and keys
]

# Field names that hold personal or clinical content: their values are never logged.
SENSITIVE_FIELDS = {
    "password", "passwd", "token", "authorization", "cookie", "set-cookie", "email", "name", "phone", "text", "message", "notes",
    "raw_notes", "body", "answers", "responses", "payload", "content", "summary", "note", "journal", "address", "bio", "formulation_text",
    "idea", "query", "prompt", "reply",
}


def redact(value: str) -> str:
    for pattern, replacement in _PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def exception_detail(exc: BaseException) -> dict[str, str]:
    """What is safe to say about an exception: its type, and for database errors the SQLSTATE code. The message is never
    logged, because it can hold anything the failing code was handling (SQLAlchemy quotes bound parameters; our own
    errors can quote a user's text)."""
    detail = {"exc_type": type(exc).__name__}
    state = getattr(getattr(exc, "orig", None), "sqlstate", None) or getattr(getattr(exc, "orig", None), "pgcode", None)
    if state:
        detail["sqlstate"] = str(state)
    return detail


_STANDARD = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime", "taskName"}


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        for key in [k for k in record.__dict__ if k not in _STANDARD]:
            value = record.__dict__[key]
            if key.lower() in SENSITIVE_FIELDS:
                record.__dict__[key] = "[redacted]"
            elif isinstance(value, str):
                record.__dict__[key] = redact(value)
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname, "logger": record.name, "msg": redact(record.getMessage()),
        }
        entry.update(log_context())
        for key, value in record.__dict__.items():
            if key not in _STANDARD and key not in entry:
                entry[key] = "[redacted]" if key.lower() in SENSITIVE_FIELDS else (redact(value) if isinstance(value, str) else value)
        if record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            frames = [f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno}:{f.name}" for f in traceback.extract_tb(record.exc_info[2])[-8:]]
            entry.update(exception_detail(exc))
            entry["exc_frames"] = frames
        return json.dumps(entry, default=str, ensure_ascii=False)


def configure_logging() -> None:
    """JSON lines on stdout for the API and worker. Idempotent. LOG_LEVEL (default INFO) and LOG_FORMAT=text for local reading."""
    root = logging.getLogger()
    if any(getattr(h, "_saarthi", False) for h in root.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler._saarthi = True  # type: ignore[attr-defined]
    handler.addFilter(RedactingFilter())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s") if os.getenv("LOG_FORMAT") == "text"
                         else JsonFormatter())
    root.handlers = [handler]
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    for name in ("uvicorn", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers, lg.propagate = [], True
    for noisy in ("httpx", "httpcore"):  # outbound request lines quote full URLs
        logging.getLogger(noisy).setLevel(logging.WARNING)
    access = logging.getLogger("uvicorn.access")  # replaced by our own request line (route template, no query string)
    access.handlers, access.propagate, access.disabled = [], False, True
