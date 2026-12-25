"""Ways to sign in beyond a password: confirming an email address, a second step with an authenticator app, and Google.

Two-step login follows RFC 6238 (six digits, 30 seconds), so any authenticator app works and nothing is sent anywhere.
Google sign-in is the standard code flow with PKCE, state and nonce; it stays hidden until GOOGLE_CLIENT_ID and
GOOGLE_CLIENT_SECRET are set. A Google account never opens an existing account just because the addresses match: the
address must have been confirmed here first, or the person connects Google from their account page while signed in."""
from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import os
import secrets
import struct
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from urllib.parse import quote, urlencode, urlsplit

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app import outbox
from backend.app.auth import (
    create_access_token,
    get_current_user,
    get_optional_current_user,
    hash_password,
    set_session_cookie,
    two_step_required,
    verify_password,
)
from backend.app.config import settings
from backend.app.db import get_db
from backend.app.models import AuditLog, PasswordResetToken, Practice, User, UserIdentity, UserMfa, UserRole
from backend.app.ratelimit import account_rate_limit, count_hit, login_rate_limit
from backend.app.schemas import BaseModel, MessageResponse
from backend.app.verification import ensure_profile

router = APIRouter(tags=["sign-in"])
STEP = 30
RECOVERY_CODES = 8
VERIFY_HOURS = 48
FLOW_COOKIE = "google_flow"
GOOGLE_AUTH, GOOGLE_TOKEN, GOOGLE_KEYS = "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token", "https://www.googleapis.com/oauth2/v3/certs"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def public_base(practice: Practice | None = None) -> str:
    """Where links in emails lead: the practice's own web address once it is live, or else Saarthi's."""
    if practice is not None and practice.custom_domain and practice.domain_live_at is not None and practice.status == "published" and practice.verified:
        return f"https://{practice.custom_domain}"
    return (os.getenv("PUBLIC_BASE_URL") or f"https://{os.getenv('DOMAIN', 'localhost')}").rstrip("/")


def account_emails_enabled() -> bool:
    return os.getenv("ACCOUNT_EMAILS", "0") == "1" and bool(os.getenv("SMTP_HOST"))


def _audit(db: Session, user: User, action: str) -> None:
    db.add(AuditLog(action=action, actor_id=user.id, entity_type="user", entity_id=user.id, details={}))


# ---------- confirming an email address ----------

def stage_verification(db: Session, user: User) -> int | None:
    """Add the email to the caller's transaction. Returns the outbox event to dispatch, or None where email is off."""
    if not account_emails_enabled() or user.email_verified:
        return None
    token = secrets.token_urlsafe(32)
    db.add(PasswordResetToken(user_id=user.id, token_hash=_sha(token), purpose="verify", expires_at=_now() + timedelta(hours=VERIFY_HOURS)))
    return outbox.add(db, "email", f"verify-email:{_sha(token)[:32]}", {
        "to": user.email, "subject": "Confirm your email for Saarthi",
        "body": (f"Use this link to confirm that this address is yours:\n{public_base()}/verify-email#token={token}\n\n"
                 "It works once and expires in two days. If you did not sign up, you can ignore this email.\n")}).id


class EmailTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


@router.post("/account/email/send-link", response_model=MessageResponse, dependencies=[Depends(account_rate_limit)])
def send_verification(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> MessageResponse:
    if user.email_verified:
        return MessageResponse(message="Your email is already confirmed")
    if not account_emails_enabled():
        raise HTTPException(status_code=501, detail="This site cannot send account emails yet")
    if not count_hit("verify_email", str(user.id), 3, 3600):
        raise HTTPException(status_code=429, detail="We have sent this several times. Please check your spam folder, or try again in an hour.")
    event = stage_verification(db, user)
    db.commit()
    if event is not None:
        outbox.dispatch(event)
    return MessageResponse(message="We have sent you a link. It works for two days.")


@router.post("/auth/email/verify", response_model=MessageResponse, dependencies=[Depends(account_rate_limit)])
def verify_email(payload: EmailTokenIn, db: Session = Depends(get_db)) -> MessageResponse:
    row = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == _sha(payload.token), PasswordResetToken.purpose == "verify").with_for_update())
    user = db.get(User, row.user_id) if row else None
    if row is None or user is None or row.used_at is not None or row.expires_at <= _now() or not user.is_active:
        raise HTTPException(status_code=410, detail="This link has expired or was already used. You can ask for a new one on your account page.")
    db.execute(update(PasswordResetToken).where(PasswordResetToken.user_id == user.id, PasswordResetToken.purpose == "verify",
                                                PasswordResetToken.used_at.is_(None)).values(used_at=_now()))
    user.email_verified_at = user.email_verified_at or _now()
    _audit(db, user, "account.email_verified")
    db.commit()
    return MessageResponse(message="Thank you. Your email is confirmed.")


# ---------- the second step ----------

def totp(secret: str, step: int) -> str:
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    at = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[at:at + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def _matching_step(row: UserMfa, code: str, now: float | None = None) -> int | None:
    """The time step this code belongs to: one step of clock drift either way, and never one used before."""
    current = int((now or time.time()) // STEP)
    for step in (current - 1, current, current + 1):
        if step > row.last_step and hmac.compare_digest(totp(row.secret, step), code):
            return step
    return None


def _normal(code: str) -> str:
    return code.replace(" ", "").replace("-", "").lower()


def _spend_code(row: UserMfa, code: str) -> bool:
    """Accept an app code or one recovery code. The caller holds the row lock and commits."""
    code = _normal(code)
    if len(code) == 6 and code.isascii() and code.isdigit():
        step = _matching_step(row, code)
        if step is not None:
            row.last_step = step
        return step is not None
    hashed = _sha(code)
    if hashed in row.recovery_hashes:
        row.recovery_hashes = [h for h in row.recovery_hashes if h != hashed]
        return True
    return False


def _mfa(db: Session, user_id: int, *, lock: bool = False) -> UserMfa | None:
    q = select(UserMfa).where(UserMfa.user_id == user_id)
    return db.scalar(q.with_for_update().execution_options(populate_existing=True) if lock else q)


def second_step_ticket(db: Session, user: User) -> str | None:
    """None when a password is enough. Otherwise proof that the first step was done, good for five minutes and nothing else."""
    row = _mfa(db, user.id)
    if row is None or row.confirmed_at is None:
        return None
    return jwt.encode({"second_step": user.id, "ver": user.token_version, "exp": _now() + timedelta(minutes=5)}, settings.jwt_secret, algorithm=settings.jwt_algorithm)


class SecondStepIn(BaseModel):
    ticket: str = Field(max_length=600)
    code: str = Field(min_length=6, max_length=20)


@router.post("/auth/login/second-step", dependencies=[Depends(login_rate_limit)])
def second_step(payload: SecondStepIn, request: Request, db: Session = Depends(get_db)) -> Response:
    from backend.app.accounts import _signed_in

    try:
        claims = jwt.decode(payload.ticket, settings.jwt_secret, algorithms=[settings.jwt_algorithm], options={"require": ["exp", "second_step"]})
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="That took too long. Please log in again.") from exc
    user = db.get(User, claims["second_step"])
    if user is None or not user.is_active or claims.get("ver") != user.token_version:
        raise HTTPException(status_code=401, detail="Please log in again.")
    if not count_hit("second_step", str(user.id), 10, 900):  # six digits must not be guessable by trying them all
        raise HTTPException(status_code=429, detail="Too many attempts. Please wait 15 minutes and try again.", headers={"Retry-After": "900"})
    row = _mfa(db, user.id, lock=True)
    if row is None or not _spend_code(row, payload.code):
        db.rollback()
        raise HTTPException(status_code=401, detail="That code is not right. Use the newest one in your app.")
    db.commit()
    return _signed_in(request, user)


class SecurityOut(BaseModel):
    email_verified: bool
    can_send_link: bool
    two_step: bool
    recovery_left: int
    has_password: bool
    google_available: bool
    google_connected: bool


class PasswordOnlyIn(BaseModel):
    password: str = Field(max_length=200)


class TwoStepSetupOut(BaseModel):
    secret: str
    link: str  # shown as a QR code


class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=20)


class RecoveryOut(BaseModel):
    codes: list[str]  # shown once


class StopTwoStepIn(PasswordOnlyIn):
    code: str = Field(min_length=6, max_length=20)


def _need_password(user: User, password: str) -> None:
    if not user.has_password:
        raise HTTPException(status_code=409, detail="Set a password for your account first")
    if not verify_password(password, user.password_hash):
        raise HTTPException(status_code=403, detail="Your password is not correct")


@router.get("/account/security", response_model=SecurityOut)
def security_overview(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> SecurityOut:
    row = _mfa(db, user.id)
    on = row is not None and row.confirmed_at is not None
    connected = db.scalar(select(UserIdentity.id).where(UserIdentity.user_id == user.id, UserIdentity.provider == "google")) is not None
    return SecurityOut(email_verified=user.email_verified, can_send_link=account_emails_enabled(), two_step=on, recovery_left=len(row.recovery_hashes) if row and on else 0,
                       has_password=user.has_password, google_available=google_available(request), google_connected=connected)


@router.post("/account/two-step/start", response_model=TwoStepSetupOut, dependencies=[Depends(account_rate_limit)])
def start_two_step(payload: PasswordOnlyIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> TwoStepSetupOut:
    _need_password(user, payload.password)
    row = _mfa(db, user.id, lock=True)
    if row is not None and row.confirmed_at is not None:
        raise HTTPException(status_code=409, detail="Two-step login is already on")
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    if row is None:
        db.add(UserMfa(user_id=user.id, secret=secret, recovery_hashes=[]))
    else:
        row.secret = secret
    db.commit()
    return TwoStepSetupOut(secret=secret, link=f"otpauth://totp/Saarthi:{quote(user.email)}?secret={secret}&issuer=Saarthi")


@router.post("/account/two-step/confirm", response_model=RecoveryOut, dependencies=[Depends(account_rate_limit)])
def confirm_two_step(payload: CodeIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> RecoveryOut:
    row = _mfa(db, user.id, lock=True)
    if row is None or row.confirmed_at is not None:
        raise HTTPException(status_code=409, detail="Start the setup again")
    if not _spend_code(row, payload.code):
        raise HTTPException(status_code=422, detail="That code is not right. Use the newest one in your app.")
    codes = [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(RECOVERY_CODES)]
    row.confirmed_at, row.recovery_hashes = _now(), [_sha(_normal(c)) for c in codes]
    _audit(db, user, "account.two_step_on")
    db.commit()
    return RecoveryOut(codes=codes)


@router.post("/account/two-step/stop", response_model=MessageResponse, dependencies=[Depends(account_rate_limit)])
def stop_two_step(payload: StopTwoStepIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> MessageResponse:
    _need_password(user, payload.password)
    row = _mfa(db, user.id, lock=True)
    if two_step_required(db, user):
        raise HTTPException(status_code=409, detail="Your practice requires two-step login, so it cannot be turned off")
    if row is not None and row.confirmed_at is not None:
        if not _spend_code(row, payload.code):
            raise HTTPException(status_code=403, detail="That code is not right. Use the newest one in your app.")
        db.delete(row)
        _audit(db, user, "account.two_step_off")
        db.commit()
    return MessageResponse(message="Two-step login is off")


# ---------- Google ----------

def google_available(request: Request) -> bool:
    """Only on the site's own address: Google sends people back there, and a practice's own domain has separate cookies."""
    return (bool(os.getenv("GOOGLE_CLIENT_ID")) and bool(os.getenv("GOOGLE_CLIENT_SECRET"))
            and request.headers.get("host", "").lower() == urlsplit(public_base()).netloc.lower())


def _callback_url() -> str:
    return f"{public_base()}/api/auth/google/callback"


@functools.lru_cache(maxsize=1)
def _google_keys() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(GOOGLE_KEYS, timeout=10)


def exchange_code(code: str, verifier: str) -> dict[str, Any]:
    """Swap the code for Google's signed statement of who this is, and check the signature, audience and issuer."""
    client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    reply = httpx.request("POST", GOOGLE_TOKEN, timeout=10, data={
        "code": code, "client_id": client_id, "client_secret": os.getenv("GOOGLE_CLIENT_SECRET", ""), "redirect_uri": _callback_url(),
        "grant_type": "authorization_code", "code_verifier": verifier})
    reply.raise_for_status()
    token = reply.json()["id_token"]
    return jwt.decode(token, _google_keys().get_signing_key_from_jwt(token).key, algorithms=["RS256"], audience=client_id,
                      issuer=["https://accounts.google.com", "accounts.google.com"], options={"require": ["exp", "iat", "sub", "nonce"]})


@router.get("/auth/google/start", dependencies=[Depends(account_rate_limit)])
def google_start(request: Request, role: Literal["client", "therapist", "practice_owner"] = "client", connect: bool = False,
                 user: User | None = Depends(get_optional_current_user)) -> Response:
    if not google_available(request):
        raise HTTPException(status_code=404, detail="Google sign-in is not available")
    if connect and user is None:
        raise HTTPException(status_code=401, detail="Please log in first")
    flow = {"state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24), "verifier": secrets.token_urlsafe(48), "role": role,
            "connect": user.id if connect and user is not None else None}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(str(flow["verifier"]).encode()).digest()).rstrip(b"=").decode()
    response = RedirectResponse(f"{GOOGLE_AUTH}?" + urlencode({
        "client_id": os.getenv("GOOGLE_CLIENT_ID"), "redirect_uri": _callback_url(), "response_type": "code", "scope": "openid email profile",
        "state": flow["state"], "nonce": flow["nonce"], "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account"}), status_code=303)
    sealed = jwt.encode(flow | {"exp": _now() + timedelta(minutes=10)}, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    response.set_cookie(FLOW_COOKIE, sealed, httponly=True, samesite="lax", secure=public_base().startswith("https"), max_age=600, path="/")
    return response


def _google_user(db: Session, claims: dict[str, Any], role: str) -> User | None:
    """The account this Google identity opens, created if the address is new. None: the address is taken and was never confirmed."""
    subject, email = str(claims["sub"]), str(claims.get("email", "")).lower()
    known = db.scalar(select(UserIdentity).where(UserIdentity.provider == "google", UserIdentity.subject == subject))
    if known is not None:
        return db.get(User, known.user_id)
    if not email or claims.get("email_verified") is not True:
        return None
    user = db.scalar(select(User).where(User.email == email))
    if user is not None and not user.email_verified:
        return None  # someone else may have signed up with this address and still know the password
    if user is None:
        user = User(email=email, password_hash=hash_password(secrets.token_hex(32)), has_password=False, role=role, language="en",
                    name=str(claims.get("name") or "")[:150] or None, email_verified_at=_now())
        db.add(user)
        db.flush()
        if role == UserRole.therapist:
            ensure_profile(db, user)
    db.add(UserIdentity(user_id=user.id, provider="google", subject=subject))
    _audit(db, user, "account.google_connected")
    db.flush()
    return user


@router.get("/auth/google/callback", dependencies=[Depends(login_rate_limit)])
def google_callback(request: Request, state: str = "", code: str = "", db: Session = Depends(get_db),
                    signed_in: User | None = Depends(get_optional_current_user)) -> Response:
    def back(path: str) -> RedirectResponse:
        response = RedirectResponse(path, status_code=303)
        response.delete_cookie(FLOW_COOKIE, path="/")
        return response

    try:
        flow = jwt.decode(request.cookies.get(FLOW_COOKIE, ""), settings.jwt_secret, algorithms=[settings.jwt_algorithm], options={"require": ["exp", "state"]})
        if not code or not hmac.compare_digest(str(flow["state"]), state):
            return back("/login?google=failed")
        claims = exchange_code(code, str(flow["verifier"]))
        if not hmac.compare_digest(str(claims.get("nonce", "")), str(flow["nonce"])):
            return back("/login?google=failed")
    except (jwt.PyJWTError, httpx.HTTPError, KeyError, ValueError):
        return back("/login?google=failed")
    try:
        if flow.get("connect"):
            if signed_in is None or signed_in.id != flow["connect"]:
                return back("/login?google=failed")
            owner = db.scalar(select(UserIdentity.user_id).where(UserIdentity.provider == "google", UserIdentity.subject == str(claims["sub"])))
            if owner is None:
                db.add(UserIdentity(user_id=signed_in.id, provider="google", subject=str(claims["sub"])))
                _audit(db, signed_in, "account.google_connected")
                db.commit()
            return back("/account?google=" + ("connected" if owner in (None, signed_in.id) else "taken"))
        user = _google_user(db, claims, str(flow["role"]))
        db.commit()
    except IntegrityError:  # the same thing twice at once, or another Google account is already connected
        db.rollback()
        return back("/account?google=taken" if flow.get("connect") else "/login?google=failed")
    if user is None:
        return back("/login?google=exists")
    if not user.is_active:
        return back("/login?google=failed")
    ticket = second_step_ticket(db, user)
    if ticket is not None:
        return back(f"/login#second-step={ticket}")
    response = back("/login?google=done")
    set_session_cookie(response, request, create_access_token(user.email, user.role, version=user.token_version))
    return response


@router.delete("/account/google", response_model=MessageResponse)
def disconnect_google(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> MessageResponse:
    if not user.has_password:
        raise HTTPException(status_code=409, detail="Set a password first, or you could not log in again")
    row = db.scalar(select(UserIdentity).where(UserIdentity.user_id == user.id, UserIdentity.provider == "google"))
    if row is not None:
        db.delete(row)
        _audit(db, user, "account.google_disconnected")
        db.commit()
    return MessageResponse(message="Google is no longer connected")
