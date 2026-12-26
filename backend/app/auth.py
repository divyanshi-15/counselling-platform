from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

import jwt
from argon2 import PasswordHasher
from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.db import get_db, set_rls_context, system_privileges
from backend.app.models import AvailabilitySlot, Booking, CasePlan, Practice, PracticeStaff, TherapistProfile, User, UserMfa, UserRole

pwd_context = PasswordHasher()
COOKIE = "access_token"
security = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return pwd_context.verify(password_hash, password)
    except Exception:
        return False


def create_access_token(subject: str, role: str, *, version: int = 0, signed_in_at: int | None = None) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": subject,
        "role": getattr(role, "value", role),
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
        "iat": now,
        "ver": version,
        "auth": signed_in_at or int(now.timestamp()),  # when the person last typed their password
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def set_session_cookie(response: Response, request: Request, token: str) -> None:
    """httpOnly always; Secure whenever the visitor came over HTTPS (Caddy says so), so plain-HTTP local use still works."""
    proto = (os.getenv("TRUST_PROXY") == "1" and request.headers.get("x-forwarded-proto")) or request.url.scheme
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=proto == "https", path="/",
                        max_age=settings.jwt_expire_minutes * 60)


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication") from exc


def rls_context_for(db: Session, user: User) -> dict[str, Any]:
    """Who the database should treat this request as: the role, the user, and the practices they belong to."""
    role = str(getattr(user.role, "value", user.role))
    practice_ids: list[int] = []
    if role == "therapist":
        practice_ids = [p for (p,) in db.execute(select(TherapistProfile.practice_id).where(
            TherapistProfile.user_id == user.id, TherapistProfile.practice_id.is_not(None))) if p is not None]
    elif role == "practice_owner":
        practice_ids = [p for (p,) in db.execute(select(Practice.id).where(Practice.owner_id == user.id))]
    return {"role": role, "user_id": user.id, "practice_ids": practice_ids}


def _token_from(request: Request, credentials: HTTPAuthorizationCredentials | None) -> tuple[str | None, bool]:
    cookie = request.cookies.get(COOKIE)
    return (cookie, True) if cookie else (credentials.credentials if credentials else None, False)


def _user_for_token(db: Session, token: str) -> tuple[User, dict[str, Any]]:
    payload = decode_access_token(token)
    email = payload.get("sub")
    if not email:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    user = db.query(User).filter(User.email == email).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="This account is not active")
    if int(payload.get("ver", 0)) != user.token_version:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="You were signed out. Please log in again.")
    set_rls_context(db, rls_context_for(db, user))
    return user, payload


def _renew_if_ageing(request: Request, response: Response, user: User, payload: dict[str, Any]) -> None:
    """Keep someone who is working signed in: past half its life the cookie is reissued, up to SESSION_MAX_HOURS after
    they typed their password. Idle sessions still end after JWT_EXPIRE_MINUTES."""
    now = datetime.now(timezone.utc).timestamp()
    signed_in_at = int(payload.get("auth") or payload.get("iat") or 0)
    if now - float(payload.get("iat", now)) < settings.jwt_expire_minutes * 30:
        return
    if now - signed_in_at < settings.session_max_hours * 3600:
        set_session_cookie(response, request, create_access_token(user.email, user.role, version=user.token_version, signed_in_at=signed_in_at))


TWO_STEP_FIRST = "Your practice asks everyone to use two-step login. Turn it on under Account to continue."


def two_step_required(db: Session, user: User) -> bool:
    if user.role not in (UserRole.therapist, UserRole.practice_owner, UserRole.front_desk):
        return False
    q = select(Practice.id).where(Practice.two_step_required.is_(True))
    if user.role == UserRole.practice_owner:
        q = q.where(Practice.owner_id == user.id)
    elif user.role == UserRole.front_desk:
        q = q.join(PracticeStaff, PracticeStaff.practice_id == Practice.id).where(PracticeStaff.user_id == user.id, PracticeStaff.status == "active")
    else:
        q = q.join(TherapistProfile, TherapistProfile.practice_id == Practice.id).where(TherapistProfile.user_id == user.id, TherapistProfile.left_practice_at.is_(None))
    with system_privileges(db):
        return db.scalar(q.limit(1)) is not None


def needs_two_step(db: Session, user: User) -> bool:
    return two_step_required(db, user) and db.scalar(select(UserMfa.id).where(UserMfa.user_id == user.id, UserMfa.confirmed_at.is_not(None))) is None


def get_current_user(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)] = None,
) -> User:
    token, from_cookie = _token_from(request, credentials)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    user, payload = _user_for_token(db, token)
    if from_cookie:
        _renew_if_ageing(request, response, user, payload)
    # Until it is on, only the pages needed to turn it on (or to sign out) work.
    path = request.scope["path"].removeprefix("/api")
    if not path.startswith(("/auth/", "/account")) and needs_two_step(db, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=TWO_STEP_FIRST)
    return user


def signed_in_recently(request: Request, minutes: int = 10) -> bool:
    token, _ = _token_from(request, None)
    if not token:
        return False
    return datetime.now(timezone.utc).timestamp() - int(decode_access_token(token).get("auth") or 0) < minutes * 60


def get_optional_current_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)] = None,
) -> User | None:
    """For public pages: an expired or revoked session is simply an anonymous visitor there."""
    token, _ = _token_from(request, credentials)
    if not token:
        return None
    try:
        return _user_for_token(db, token)[0]
    except HTTPException:
        return None


def require_roles(*roles: UserRole | str):
    def dependency(user: Annotated[User, Depends(get_current_user)]) -> User:
        normalized = {getattr(role, "value", role) for role in roles}
        if getattr(user.role, "value", user.role) not in normalized:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
        return user

    return dependency


def can_access_client_data(user: User, target_user_id: int) -> bool:
    if user.role == "admin":
        return True
    if user.role == "client":
        return user.id == target_user_id
    return False


def can_access_therapist_data(user: User, therapist_user_id: int) -> bool:
    if user.role == "admin":
        return True
    if user.role == "therapist":
        return user.id == therapist_user_id
    return False


def can_access_practice_owner_data(user: User, owner_user_id: int) -> bool:
    if user.role == "admin":
        return True
    if user.role == "practice_owner":
        return user.id == owner_user_id
    return False


def therapist_has_client(db: Session, therapist_user_id: int, client_id: int) -> bool:
    """A therapist may read a client only with a booking or a case plan between them."""
    booked = db.scalar(
        select(Booking.id)
        .join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id)
        .join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id)
        .where(TherapistProfile.user_id == therapist_user_id, Booking.client_id == client_id,
               Booking.status != "cancelled")
        .limit(1)
    )
    if booked is not None:
        return True
    return db.scalar(select(CasePlan.id).where(CasePlan.therapist_user_id == therapist_user_id,
                                               CasePlan.client_id == client_id).limit(1)) is not None


def require_therapist_of_client(
    client_id: int,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Clinical routes: only the client's own therapist. Owners, admins, other therapists and clients get 403."""
    if user.role != UserRole.therapist or not therapist_has_client(db, user.id, client_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    return user
