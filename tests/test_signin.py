"""Confirming an email, two-step login, and signing in with Google."""
from __future__ import annotations

import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from test_accounts import _browser, _token, _user, mail  # noqa: F401
from test_crypto import _dump

from backend.app import signin
from backend.app.config import settings
from backend.app.db import SessionLocal
from backend.app.main import app
from backend.app.models import TherapistProfile, User, UserMfa
from backend.scripts.reset_two_step import reset

PW = "first-password"


# ---------- email ----------

def test_a_new_account_confirms_its_email_once(mail) -> None:
    c, email = TestClient(app), f"new-{uuid4().hex}@example.com"
    assert c.post("/auth/register", json={"email": email, "password": PW, "name": "Asha"}).json()["email_verified"] is False
    token = _token(mail[-1])
    assert _dump(token) == []  # only its hash is kept
    assert c.post("/auth/password/reset", json={"token": token, "new_password": "another-one"}).status_code == 410  # this link does one thing
    assert c.post("/auth/email/verify", json={"token": token}).status_code == 200
    assert c.post("/auth/email/verify", json={"token": token}).status_code == 410
    b = _browser(email)
    assert b.get("/auth/me").json()["email_verified"] is True
    sent = len(mail)
    assert "already confirmed" in b.post("/account/email/send-link").json()["message"] and len(mail) == sent


def test_links_are_limited_and_need_working_email(mail, monkeypatch) -> None:
    b = _browser(_user()[1])
    assert [b.post("/account/email/send-link").status_code for _ in range(4)] == [200, 200, 200, 429]
    monkeypatch.setenv("ACCOUNT_EMAILS", "0")
    assert b.post("/account/email/send-link").status_code == 501


# ---------- two steps ----------

def test_codes_match_the_published_examples() -> None:
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # RFC 6238, appendix B (last six digits)
    assert [signin.totp(secret, t // 30) for t in (59, 1111111109, 2000000000)] == ["287082", "081804", "279037"]


def _turn_on(email: str) -> tuple[TestClient, str, list[str]]:
    b = _browser(email)
    assert b.post("/account/two-step/start", json={"password": "wrong"}).status_code == 403
    secret = b.post("/account/two-step/start", json={"password": PW}).json()["secret"]
    assert b.post("/account/two-step/confirm", json={"code": "000000"}).status_code == 422
    assert b.get("/account/security").json()["two_step"] is False
    codes = b.post("/account/two-step/confirm", json={"code": signin.totp(secret, int(time.time() // 30))}).json()["codes"]
    return b, secret, codes


def _first_step(email: str) -> tuple[TestClient, str]:
    c = TestClient(app)
    r = c.post("/auth/login", json={"email": email, "password": PW})
    assert r.status_code == 200 and "set-cookie" not in r.headers and r.json()["user"] is None
    assert c.get("/auth/me", headers={"Authorization": f"Bearer {r.json()['ticket']}"}).status_code == 401  # the ticket is not a session
    return c, r.json()["ticket"]


def test_two_step_login(monkeypatch) -> None:
    uid, email = _user("therapist")
    b, secret, codes = _turn_on(email)
    assert _dump(secret) == [] and _dump(codes[0]) == [] and len(codes) == 8
    c, ticket = _first_step(email)
    with SessionLocal() as db:
        now = db.scalars(select(UserMfa).where(UserMfa.user_id == uid)).one().last_step  # not the clock: the 30 seconds may have turned over since
    used = signin.totp(secret, now)
    assert c.post("/auth/login/second-step", json={"ticket": ticket, "code": used}).status_code == 401  # spent when it was set up
    r = c.post("/auth/login/second-step", json={"ticket": ticket, "code": signin.totp(secret, now + 1)})
    assert r.status_code == 200 and r.json()["user"]["id"] == uid and c.get("/auth/me").status_code == 200
    # a recovery code works once, with or without its dashes
    c, ticket = _first_step(email)
    assert c.post("/auth/login/second-step", json={"ticket": ticket, "code": codes[0].replace("-", "").upper()}).status_code == 200
    assert c.post("/auth/login/second-step", json={"ticket": ticket, "code": codes[0]}).status_code == 401
    assert b.get("/account/security").json()["recovery_left"] == 7
    assert b.post("/account/two-step/stop", json={"password": PW, "code": "123456"}).status_code == 403
    assert b.post("/account/two-step/stop", json={"password": PW, "code": codes[1]}).status_code == 200
    assert _browser(email).get("/auth/me").status_code == 200


def test_codes_cannot_be_guessed_and_tickets_die_with_the_password() -> None:
    uid, email = _user()
    _turn_on(email)
    c, ticket = _first_step(email)
    assert [c.post("/auth/login/second-step", json={"ticket": ticket, "code": "111111"}).status_code for _ in range(11)][-1] == 429
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == uid).values(token_version=5))
        db.commit()
    assert c.post("/auth/login/second-step", json={"ticket": ticket, "code": "111111"}).status_code == 401
    assert reset(email) and "ticket" not in TestClient(app).post("/auth/login", json={"email": email, "password": PW}).json()


# ---------- Google ----------

@pytest.fixture
def google(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret")
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://testserver")
    claims: dict = {}

    def visit(c: TestClient, start: str = "", **change):
        r = c.get(f"/auth/google/start{start}", follow_redirects=False)
        assert r.status_code == 303, r.text
        q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
        assert q["code_challenge_method"] == "S256" and q["redirect_uri"] == "http://testserver/api/auth/google/callback"
        reply = claims | {"nonce": q["nonce"]} | change
        monkeypatch.setattr(signin, "exchange_code", lambda code, verifier: reply)
        return c.get("/auth/google/callback", params={"state": change.get("state", q["state"]), "code": "abc"}, follow_redirects=False).headers["location"]

    def person(email: str, sub: str | None = None, **more):
        claims.clear()
        claims.update({"sub": sub or uuid4().hex, "email": email, "email_verified": True, "name": "Asha Rao"} | more)
        return claims
    return visit, person


def test_google_creates_an_account_and_then_opens_it(google) -> None:
    visit, person = google
    email = f"g-{uuid4().hex}@example.com"
    person(email)
    c = TestClient(app)
    assert visit(c, "?role=therapist") == "/login?google=done"
    me = c.get("/auth/me").json()
    assert (me["email"], me["role"], me["email_verified"], me["has_password"]) == (email, "therapist", True, False)
    with SessionLocal() as db:
        assert db.scalar(select(TherapistProfile).where(TherapistProfile.user_id == me["id"])) is not None
    again = TestClient(app)
    assert visit(again, "?role=client") == "/login?google=done" and again.get("/auth/me").json()["role"] == "therapist"
    # things that need a password ask for one to be set; a fresh sign-in is enough to set the first
    assert c.post("/account/deletion", json={"password": ""}).status_code == 409 and c.delete("/account/google").status_code == 409
    assert c.post("/account/two-step/start", json={"password": ""}).status_code == 409
    assert c.post("/auth/password/change", json={"new_password": "a-new-password"}).status_code == 200
    assert c.delete("/account/google").status_code == 200 and _browser(email, "a-new-password").get("/account/security").json()["google_connected"] is False


def test_an_old_sign_in_cannot_set_the_first_password(google) -> None:
    visit, person = google
    person(f"g-{uuid4().hex}@example.com")
    c = TestClient(app)
    visit(c)
    claims = jwt.decode(c.cookies["access_token"], settings.jwt_secret, algorithms=["HS256"])
    old = jwt.encode(claims | {"auth": int(time.time()) - 3600}, settings.jwt_secret, algorithm="HS256")
    fresh = TestClient(app, cookies={"access_token": old})
    assert fresh.post("/auth/password/change", json={"new_password": "a-new-password"}).status_code == 403


def test_google_never_takes_over_an_unconfirmed_account(google) -> None:
    visit, person = google
    uid, email = _user()
    person(email)
    c = TestClient(app)
    assert visit(c) == "/login?google=exists" and c.get("/auth/me").status_code == 401
    b = _browser(email)  # connecting from inside the account is fine
    assert visit(b, "?connect=true") == "/account?google=connected"
    c = TestClient(app)
    assert visit(c) == "/login?google=done" and c.get("/auth/me").json()["id"] == uid
    other = _browser(_user()[1])
    assert visit(other, "?connect=true") == "/account?google=taken"
    person(f"x-{uuid4().hex}@example.com", email_verified=False)
    assert visit(TestClient(app)) == "/login?google=exists"


def test_google_still_asks_for_the_second_step(google) -> None:
    visit, person = google
    _, email = _user()
    b, _, codes = _turn_on(email)
    person(email)
    visit(b, "?connect=true")
    c = TestClient(app)
    where = visit(c)
    assert where.startswith("/login#second-step=") and c.get("/auth/me").status_code == 401
    assert c.post("/auth/login/second-step", json={"ticket": where.split("=", 1)[1], "code": codes[3]}).status_code == 200


def test_google_refuses_forged_returns(google, monkeypatch) -> None:
    visit, person = google
    person(f"f-{uuid4().hex}@example.com")
    assert visit(TestClient(app), state="other") == "/login?google=failed"
    assert visit(TestClient(app), nonce="other") == "/login?google=failed"
    assert TestClient(app).get("/auth/google/callback?state=a&code=b", follow_redirects=False).headers["location"] == "/login?google=failed"

    def down(code, verifier):
        raise httpx.ConnectError("down")
    c = TestClient(app)
    r = c.get("/auth/google/start", follow_redirects=False)
    monkeypatch.setattr(signin, "exchange_code", down)
    state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    assert c.get("/auth/google/callback", params={"state": state, "code": "x"}, follow_redirects=False).headers["location"] == "/login?google=failed"
    assert TestClient(app).get("/auth/google/start?connect=true", follow_redirects=False).status_code == 401


def test_google_is_hidden_without_keys_and_on_other_addresses(google, monkeypatch) -> None:
    assert TestClient(app).get("/config").json()["google"] is True
    assert TestClient(app, base_url="http://calmminds.example").get("/config").json()["google"] is False
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "")
    assert TestClient(app).get("/config").json()["google"] is False
    assert TestClient(app).get("/auth/google/start", follow_redirects=False).status_code == 404


