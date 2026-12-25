"""Checks that protect every request, whatever route it is for."""
from __future__ import annotations

import os
from urllib.parse import urlsplit

from fastapi import Request
from starlette.requests import HTTPConnection

from backend.app.config import settings

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
PLACEHOLDER_SECRETS = {"", "dev-secret", "change-me-in-production"}


class UnsafeConfigError(RuntimeError):
    pass


def assert_safe_secrets() -> None:
    """Anyone can read the placeholder in .env.example, so with it they could sign themselves in as any user."""
    if os.getenv("APP_ENV", "development") == "production" and settings.jwt_secret in PLACEHOLDER_SECRETS:
        raise UnsafeConfigError("JWT_SECRET must be set to a private random value when APP_ENV=production")
    if os.getenv("APP_ENV", "development") == "production":
        for name, example in (("POSTGRES_PASSWORD", "postgres"), ("APP_DB_PASSWORD", "app_user")):
            if os.getenv(name) == example:
                raise UnsafeConfigError(f"{name} still has its example value, which anyone can read. Set a long random one.")


def is_cross_site_write(request: Request) -> bool:
    """CSRF guard for cookie sessions, on top of SameSite=Lax: a browser says where a state-changing request came from, and
    only our own pages may send one. Callers without these headers (scripts, tests) are not browsers and carry no ambient cookie."""
    if request.method in SAFE_METHODS or "access_token" not in request.cookies:
        return False
    if request.headers.get("sec-fetch-site") == "cross-site":
        return True
    return not is_our_origin(request)


def is_our_origin(request: HTTPConnection) -> bool:
    """No Origin header means the caller is not a browser."""
    origin = request.headers.get("origin")
    if not origin:
        return True
    allowed = {request.headers.get("host", "").lower(), urlsplit(os.getenv("PUBLIC_BASE_URL", "")).netloc.lower()} - {""}
    try:
        return urlsplit(origin).netloc.lower() in allowed
    except ValueError:  # not an address at all
        return False
