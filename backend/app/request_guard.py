"""What happens to a request before any route sees it: a size limit, and text that can always be stored and answered.

Half a character or a NUL cannot be saved or sent back. Left alone they turned a cry for help into a server error, so they
are replaced here, before the safety check reads the text."""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.app.clinical import crisis_heard
from backend.app.exercises import with_notice
from backend.app.logging_config import log_context
from backend.app.safety import crisis_message

log = logging.getLogger(__name__)
JSON_LIMIT, UPLOAD_LIMIT = 1024 * 1024, 6 * 1024 * 1024
_SUSPECT = re.compile(rb"\\u(?:0000|[dD][89a-fA-F])")
_BROKEN = re.compile("[\ud800-\udfff\x00]")
SIGNED = "/payments/razorpay/"  # checked against the exact bytes that were sent


def clean(value: Any) -> Any:
    if isinstance(value, str):
        return _BROKEN.sub("\ufffd", value)
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {clean(k): clean(v) for k, v in value.items()}
    return value


def _clean_json(body: bytes) -> bytes:
    if not _SUSPECT.search(body):
        return body
    try:
        return json.dumps(clean(json.loads(body))).encode()
    except (ValueError, RecursionError):
        return body  # not JSON: the route says so


class RequestGuard:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        plain = not headers.get(b"content-type", b"").lower().startswith((b"multipart/", b"audio/", b"application/octet-stream"))
        limit = JSON_LIMIT if plain else UPLOAD_LIMIT
        declared = headers.get(b"content-length", b"")
        too_big = declared.isdigit() and (len(declared) > 12 or int(declared) > limit)
        body = b""
        while not too_big:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            too_big = len(body) > limit
            if not message.get("more_body"):
                break
        if too_big:
            await JSONResponse({"detail": "This is too large to send"}, status_code=413, headers={"Connection": "close"})(scope, receive, send)
            return
        if plain and SIGNED not in scope["path"]:
            body = _clean_json(body)
        scope = {**scope, "headers": [(k, v) for k, v in scope["headers"] if k not in (b"content-length", b"transfer-encoding")] + [(b"content-length", str(len(body)).encode())]}
        sent = False

        async def replay() -> Message:
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)


def _invalid(request: Request, exc: Exception) -> JSONResponse:
    """What is wrong and where, never the value itself: it may be private, huge or impossible to send back."""
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    return JSONResponse({"detail": [clean({"type": e["type"], "loc": [p if isinstance(p, int) else str(p)[:100] for p in e["loc"]], "msg": e["msg"][:300]}) for e in errors]}, status_code=422)


def crisis_reply() -> JSONResponse | None:
    """The fixed message, when a client's words were a crisis and then something broke. No alert could be saved, and the
    message says so. Both languages, because who is asking may be the very thing that could not be read."""
    if not crisis_heard.get() or log_context().get("role") not in ("client", None):
        return None
    log.error("a crisis message was answered but the alert could not be saved")
    return JSONResponse(with_notice({"status": "crisis", "message": crisis_message("en", alerted=False) + "\n\n" + crisis_message("hi", alerted=False)}))


def _impossible(request: Request, exc: Exception) -> JSONResponse:
    if (reply := crisis_reply()) is not None:
        return reply
    log.info("impossible value refused: %s", type(exc).__name__)
    return JSONResponse({"detail": "One of these values is not possible"}, status_code=422)


def install(app: FastAPI) -> None:
    app.add_middleware(RequestGuard)
    app.add_exception_handler(RequestValidationError, _invalid)
    for kind in (DataError, UnicodeEncodeError, OverflowError):  # a number too large for the database, half a character in an address, a date past the year 9999
        app.add_exception_handler(kind, _impossible)

