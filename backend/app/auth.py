from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

from argon2 import PasswordHasher
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.db import get_db, set_rls_context
from backend.app.models import AvailabilitySlot, Booking, CasePlan, Practice, TherapistProfile, User, UserRole

pwd_context = PasswordHasher()
security = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return pwd_context.verify(password_hash, password)
    except Exception:
        return False


def create_access_token(subject: str, role: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": subject,
        "role": getattr(role, "value", role),
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
        "iat": now,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError as exc:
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


def get_current_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)] = None,
) -> User:
    token = request.cookies.get("access_token")
    if not token and credentials:
        token = credentials.credentials
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    payload = decode_access_token(token)
    email = payload.get("sub")
    if not email:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    user = db.query(User).filter(User.email == email).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    set_rls_context(db, rls_context_for(db, user))
    return user


def get_optional_current_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)] = None,
) -> User | None:
    token = request.cookies.get("access_token")
    if not token and credentials:
        token = credentials.credentials
    if not token:
        return None
    payload = decode_access_token(token)
    email = payload.get("sub")
    if not email:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    user = db.query(User).filter(User.email == email).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    set_rls_context(db, rls_context_for(db, user))
    return user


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
        .where(TherapistProfile.user_id == therapist_user_id, Booking.client_id == client_id)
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
