"""Accounts: sign-in, sessions and passwords."""
from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app import auth, outbox, ratelimit, security
from backend.app.config import settings
from backend.app.db import SessionLocal
from backend.app.main import app
from backend.app.models import PasswordResetToken, User


def test_the_app_hashes_passwords_at_full_strength(cheap_password_hashing) -> None:
    real = cheap_password_hashing  # what the app uses outside tests
    assert real.time_cost >= 3 and real.memory_cost >= 64 * 1024 and real.type.name == "ID"


def _user(role: str = "client", password: str = "first-password") -> tuple[int, str]:
    with SessionLocal() as db:
        u = User(email=f"acct-{uuid4().hex}@example.com", password_hash=auth.hash_password(password), role=role, language="en", name="Asha")
        db.add(u)
        db.commit()
        return u.id, u.email


def _browser(email: str, password: str = "first-password", *, https: bool = False) -> TestClient:
    c = TestClient(app, base_url="https://testserver" if https else "http://testserver")
    r = c.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def mail(monkeypatch):
    sent: list[dict] = []
    monkeypatch.setenv("ACCOUNT_EMAILS", "1")
    monkeypatch.setenv("SMTP_HOST", "mail.example.com")
    monkeypatch.setitem(outbox.SENDERS, "email", lambda p: sent.append(p) or outbox.Result("sent"))
    return sent


def _token(message: dict) -> str:
    return re.search(r"#token=([\w-]+)", message["body"]).group(1)


def test_login_keeps_the_token_out_of_the_body_and_marks_the_cookie_secure_over_https() -> None:
    _, email = _user()
    for base, secure in (("http://testserver", False), ("https://testserver", True)):
        r = TestClient(app, base_url=base).post("/auth/login", json={"email": email, "password": "first-password"})
        cookie = r.headers["set-cookie"].lower()
        assert "token" not in r.json() and "httponly" in cookie and "samesite=lax" in cookie
        assert ("secure" in cookie) is secure


def test_a_deactivated_account_cannot_sign_in_or_keep_using_a_session() -> None:
    uid, email = _user()
    c = _browser(email)
    with SessionLocal() as db:
        db.get(User, uid).is_active = False
        db.commit()
    assert c.get("/auth/me").status_code == 401
    assert TestClient(app).post("/auth/login", json={"email": email, "password": "first-password"}).status_code == 401


def test_repeated_wrong_passwords_are_slowed_but_unknown_and_known_accounts_look_the_same(monkeypatch) -> None:
    monkeypatch.setenv("RATE_LIMIT_FAILED_LOGINS", "3")
    _, email = _user()
    c = TestClient(app)
    for address in (email, f"nobody-{uuid4().hex}@example.com"):
        replies = [c.post("/auth/login", json={"email": address, "password": "wrong"}) for _ in range(4)]
        assert [r.status_code for r in replies] == [401, 401, 401, 429]
        assert {r.json()["detail"] for r in replies[:3]} == {"Invalid email or password"}
    assert c.post("/auth/login", json={"email": email, "password": "first-password"}).status_code == 429  # a lucky guess does not get in either
    monkeypatch.setenv("RATE_LIMIT_LOGIN_PER_MIN", "2")
    ratelimit.reset()
    assert [c.post("/auth/login", json={"email": email, "password": "first-password"}).status_code for _ in range(3)] == [200, 200, 429]


def test_changing_the_password_signs_out_other_devices_only() -> None:
    _, email = _user()
    here, there = _browser(email), _browser(email)
    assert here.post("/auth/password/change", json={"current_password": "nope", "new_password": "second-password"}).status_code == 403
    assert here.post("/auth/password/change", json={"current_password": "first-password", "new_password": "short"}).status_code == 422
    assert here.post("/auth/password/change", json={"current_password": "first-password", "new_password": "second-password"}).status_code == 200
    assert here.get("/auth/me").status_code == 200 and there.get("/auth/me").status_code == 401
    _browser(email, "second-password")


def test_log_out_everywhere_ends_every_session() -> None:
    _, email = _user()
    a, b = _browser(email), _browser(email)
    stolen = b.cookies["access_token"]
    assert a.post("/auth/logout-everywhere").status_code == 200
    assert b.get("/auth/me").status_code == 401
    assert TestClient(app).get("/auth/me", headers={"Authorization": f"Bearer {stolen}"}).status_code == 401


def test_password_reset_link_works_once_and_ends_sessions(mail) -> None:
    _, email = _user()
    old = _browser(email)
    c = TestClient(app)
    known = c.post("/auth/password/forgot", json={"email": email.upper()})
    unknown = c.post("/auth/password/forgot", json={"email": f"nobody-{uuid4().hex}@example.com"})
    assert known.status_code == unknown.status_code == 200 and known.json() == unknown.json()
    assert [m["to"] for m in mail] == [email]
    token = _token(mail[0])
    with SessionLocal() as db:
        assert db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == token)) is None  # only a hash is stored
    assert c.post("/auth/password/reset", json={"token": token, "new_password": "second-password"}).status_code == 200
    assert c.post("/auth/password/reset", json={"token": token, "new_password": "third-password"}).status_code == 410
    assert c.post("/auth/password/reset", json={"token": "x" * 43, "new_password": "third-password"}).status_code == 410
    assert old.get("/auth/me").status_code == 401
    _browser(email, "second-password")


def test_reset_links_expire_and_are_replaced_by_a_password_change(mail) -> None:
    uid, email = _user()
    c = TestClient(app)
    for _ in range(5):
        c.post("/auth/password/forgot", json={"email": email})
    assert len(mail) == 3  # at most three an hour to one address
    with SessionLocal() as db:
        db.query(PasswordResetToken).filter(PasswordResetToken.token_hash == hashlib.sha256(_token(mail[0]).encode()).hexdigest()).update(
            {"expires_at": datetime.now(timezone.utc) - timedelta(minutes=1)})
        db.commit()
    assert c.post("/auth/password/reset", json={"token": _token(mail[0]), "new_password": "second-password"}).status_code == 410
    _browser(email).post("/auth/password/change", json={"current_password": "first-password", "new_password": "second-password"})
    assert c.post("/auth/password/reset", json={"token": _token(mail[1]), "new_password": "third-password"}).status_code == 410


def test_without_working_email_reset_says_so(monkeypatch) -> None:
    monkeypatch.setenv("ACCOUNT_EMAILS", "0")
    c = TestClient(app)
    assert c.get("/config").json()["password_reset"] is False
    assert c.post("/auth/password/forgot", json={"email": "a@example.com"}).status_code == 501


def _aged_token(email: str, *, age_minutes: int, signed_in_hours: float) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": email, "role": "client", "ver": 0, "iat": now - timedelta(minutes=age_minutes), "exp": now + timedelta(minutes=10),
                       "auth": int((now - timedelta(hours=signed_in_hours)).timestamp())}, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def test_an_active_session_is_renewed_until_the_daily_limit() -> None:
    _, email = _user()
    half = settings.jwt_expire_minutes // 2
    for age, hours, renewed in ((1, 0.1, False), (half + 5, 1, True), (half + 5, settings.session_max_hours + 1, False)):
        c = TestClient(app, cookies={"access_token": _aged_token(email, age_minutes=age, signed_in_hours=hours)})
        r = c.get("/auth/me")
        assert r.status_code == 200 and ("set-cookie" in r.headers) is renewed, (age, hours)


def test_other_sites_cannot_send_changes_with_a_visitors_cookie() -> None:
    _, email = _user()
    c = _browser(email)
    assert c.patch("/auth/me", json={"name": "Mallory"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.patch("/auth/me", json={"name": "Mallory"}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.patch("/auth/me", json={"name": "Mallory"}, headers={"Origin": "null"}).status_code == 403
    assert c.get("/auth/me", headers={"Origin": "https://evil.example"}).json()["name"] == "Asha"
    assert c.patch("/auth/me", json={"name": "Asha R", "language": "hi"}, headers={"Origin": "http://testserver"}).json()["language"] == "hi"


def test_production_refuses_the_placeholder_signing_secret(monkeypatch) -> None:
    for name in ("POSTGRES_PASSWORD", "APP_DB_PASSWORD"):
        monkeypatch.setenv(name, "private")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setattr(security, "settings", replace(settings, jwt_secret="change-me-in-production"))
    with pytest.raises(security.UnsafeConfigError):
        security.assert_safe_secrets()
    monkeypatch.setattr(security, "settings", replace(settings, jwt_secret=uuid4().hex))
    security.assert_safe_secrets()


def test_timestamps_carry_their_offset() -> None:
    uid, _ = _user()
    with SessionLocal() as db:
        assert db.get(User, uid).created_at.utcoffset() == timedelta(0)


def test_export_holds_the_clients_own_words_and_nobody_elses() -> None:
    _, mine = _user()
    _, theirs = _user()
    a, b = _browser(mine), _browser(theirs)
    a.post("/client/journal", json={"text": "Walked by the lake"}, headers={"Idempotency-Key": uuid4().hex})
    b.post("/client/journal", json={"text": "Somebody else's entry"}, headers={"Idempotency-Key": uuid4().hex})
    a.put("/client/mood", json={"mood": 4, "sleep_hours": 7})
    r = a.get("/client/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"] and "no-store" in r.headers["cache-control"]
    data = r.json()
    assert [j["text"] for j in data["journal"]] == ["Walked by the lake"] and data["mood_checkins"][0]["mood"] == 4
    assert "Somebody else" not in r.text and "password" not in r.text and data["account"]["email"] == mine
    _, therapist = _user("therapist")
    assert _browser(therapist).get("/client/export").status_code == 403
