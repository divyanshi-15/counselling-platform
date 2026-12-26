"""Sign-up, sign-in, sessions, passwords and a client's copy of their own data.

Sessions are stateless JWTs in an httpOnly cookie. Each carries the user's `token_version`; raising it (password change,
reset, or "log out everywhere") ends every session at once. Password reset is by single-use emailed link and is offered
only where ACCOUNT_EMAILS=1, so a deployment without working email never pretends to have sent one."""
from __future__ import annotations

import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app import outbox
from backend.app.auth import (
    COOKIE,
    create_access_token,
    get_current_user,
    hash_password,
    needs_two_step,
    require_roles,
    set_session_cookie,
    signed_in_recently,
    verify_password,
)
from backend.app.db import get_db, system_privileges
from backend.app.models import (
    Assessment,
    Assignment,
    AuditLog,
    AvailabilitySlot,
    Booking,
    Checkin,
    ClientPackage,
    ConsentRecord,
    Exercise,
    Group,
    GroupMember,
    IntakeResponse,
    Invoice,
    JournalEntry,
    Message,
    MessageFile,
    MoodCheckin,
    PasswordResetToken,
    Practice,
    Programme,
    ProgrammeMember,
    ReminderPreference,
    Review,
    SessionCheck,
    TherapistProfile,
    User,
    UserRole,
    WaitlistEntry,
)
from backend.app.ratelimit import account_rate_limit, client_ip, client_rate_limit, count_hit, hits, login_rate_limit
from backend.app.reach import preference
from backend.app.schemas import (
    AccountUpdateIn,
    MessageResponse,
    PasswordChangeIn,
    PasswordForgotIn,
    PasswordResetIn,
    UserCreate,
    UserLogin,
    UserOut,
)
from backend.app.signin import account_emails_enabled, google_available, second_step_ticket, stage_verification
from backend.app.verification import ensure_profile

router = APIRouter(tags=["accounts"])

SELF_REGISTER_ROLES = {UserRole.client, UserRole.therapist, UserRole.practice_owner}
RESET_MINUTES = 60
FAILED_LOGIN_WINDOW = 900
_dummy_hash: str | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _spend_the_same_time(password: str) -> None:
    """Unknown addresses cost one hash check too, so response time does not reveal who has an account."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password(secrets.token_hex(16))
    verify_password(password, _dummy_hash)


def _signed_in(request: Request, user: User) -> JSONResponse:
    response = JSONResponse({"message": "Logged in", "user": UserOut.model_validate(user, from_attributes=True).model_dump()})
    set_session_cookie(response, request, create_access_token(user.email, user.role, version=user.token_version))
    return response


def _audit(db: Session, user: User, action: str) -> None:
    db.add(AuditLog(action=action, actor_id=user.id, entity_type="user", entity_id=user.id, details={}))


@router.post("/auth/register", response_model=UserOut, dependencies=[Depends(account_rate_limit)])
def register(payload: UserCreate, background: BackgroundTasks, db: Session = Depends(get_db)) -> User:
    if payload.role not in SELF_REGISTER_ROLES:
        raise HTTPException(status_code=403, detail="Role cannot be self-registered")
    if db.query(User).filter(User.email == payload.email.lower()).first():
        raise HTTPException(status_code=400, detail="User already exists")
    user = User(email=payload.email.lower(), password_hash=hash_password(payload.password), role=payload.role,
                language=payload.language, name=payload.name, is_verified=False)
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:  # two sign-ups with one address at the same moment
        db.rollback()
        raise HTTPException(status_code=400, detail="User already exists") from exc
    if user.role == UserRole.therapist:
        ensure_profile(db, user)
    event = stage_verification(db, user)
    db.commit()
    db.refresh(user)
    if event is not None:
        background.add_task(outbox.dispatch, event)
    return user


@router.post("/auth/login", dependencies=[Depends(login_rate_limit)])
def login(payload: UserLogin, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    email = payload.email.lower()
    # Guessing one account is slowed from one address first, and from many addresses together. Only failures count, and
    # the limit is checked before the password: otherwise the right guess would still get in.
    account, limit = _sha(email)[:16], int(os.getenv("RATE_LIMIT_FAILED_LOGINS", "20"))
    here = f"{account}:{client_ip(request)}"
    if hits("login_failed", here, FAILED_LOGIN_WINDOW) >= limit or hits("login_failed", account, FAILED_LOGIN_WINDOW) >= limit * 5:
        raise HTTPException(status_code=429, detail="Too many failed attempts. Please wait 15 minutes and try again.",
                            headers={"Retry-After": str(FAILED_LOGIN_WINDOW)})
    user = db.query(User).filter(User.email == email).first()
    if user is None:
        _spend_the_same_time(payload.password)
    if user is None or not verify_password(payload.password, user.password_hash) or not user.is_active:
        count_hit("login_failed", here, limit, FAILED_LOGIN_WINDOW)
        count_hit("login_failed", account, limit * 5, FAILED_LOGIN_WINDOW)
        raise HTTPException(status_code=401, detail="Invalid email or password")
    ticket = second_step_ticket(db, user)
    if ticket is not None:
        return JSONResponse({"message": "One more step", "user": None, "ticket": ticket})
    return _signed_in(request, user)


DEMO_ACCOUNTS = {"client": "client@example.com", "therapist": "therapist@example.com", "practice_owner": "owner@example.com",
                 "front_desk": "frontdesk@example.com"}


def _demo_mode() -> bool:
    return os.getenv("DEMO_MODE", "0") == "1"


@router.get("/config")
def public_config(request: Request) -> dict[str, object]:
    return {"demo_mode": _demo_mode(), "password_reset": account_emails_enabled(), "google": google_available(request)}


@router.post("/auth/demo-login")
def demo_login(role: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    email = DEMO_ACCOUNTS.get(role)
    if not _demo_mode() or email is None or role == UserRole.admin:
        raise HTTPException(status_code=404, detail="Not found")
    user = db.query(User).filter(User.email == email).first()
    if not user or user.role == UserRole.admin:
        raise HTTPException(status_code=404, detail="Demo data not seeded")
    return _signed_in(request, user)


@router.post("/auth/logout")
def logout() -> JSONResponse:
    response = JSONResponse({"message": "Logged out"})
    response.delete_cookie(COOKIE)
    return response


@router.post("/auth/logout-everywhere", response_model=MessageResponse)
def logout_everywhere(response: Response, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> MessageResponse:
    user.token_version += 1
    _audit(db, user, "account.logout_everywhere")
    db.commit()
    response.headers.append("set-cookie", f"{COOKIE}=; Max-Age=0; Path=/; HttpOnly; SameSite=lax")
    return MessageResponse(message="You have been logged out on every device")


@router.get("/auth/me", response_model=UserOut)
def me(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(user, from_attributes=True).model_copy(update={"needs_two_step": needs_two_step(db, user)})


@router.patch("/auth/me", response_model=UserOut)
def update_me(payload: AccountUpdateIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> User:
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(user, field, value.strip() or user.name if field == "name" else value)
    db.commit()
    return user


# ---------- passwords ----------

def _set_password(db: Session, user: User, password: str, action: str) -> None:
    """Every session ends and every outstanding reset link stops working."""
    user.password_hash = hash_password(password)
    user.has_password = True
    user.token_version += 1
    db.execute(update(PasswordResetToken).where(PasswordResetToken.user_id == user.id, PasswordResetToken.purpose == "reset",
                                                PasswordResetToken.used_at.is_(None)).values(used_at=_now()))
    _audit(db, user, action)


@router.post("/auth/password/change", dependencies=[Depends(account_rate_limit)])
def change_password(payload: PasswordChangeIn, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> JSONResponse:
    if not user.has_password:  # signed up with Google: a first password needs a sign-in from the last few minutes instead
        if not signed_in_recently(request):
            raise HTTPException(status_code=403, detail="Please log out, log in with Google again, and then set your password")
    elif not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=403, detail="Your current password is not correct")
    _set_password(db, user, payload.new_password, "account.password_change")
    db.commit()
    return _signed_in(request, user)  # this device stays signed in; the others do not


@router.post("/auth/password/forgot", response_model=MessageResponse, dependencies=[Depends(account_rate_limit)])
def forgot_password(payload: PasswordForgotIn, background: BackgroundTasks, db: Session = Depends(get_db)) -> MessageResponse:
    if not account_emails_enabled():
        raise HTTPException(status_code=501, detail="Password reset by email is not available. Please use the contact page.")
    answer = MessageResponse(message="If that address has an account, a reset link is on its way. It works once, for one hour.")
    email = payload.email.lower()
    user = db.query(User).filter(User.email == email, User.is_active.is_(True)).first()
    if user is None or not count_hit("password_forgot", _sha(email)[:16], 3, 3600):
        return answer  # same words either way: this page never reveals who has an account
    token = secrets.token_urlsafe(32)
    db.add(PasswordResetToken(user_id=user.id, token_hash=_sha(token), expires_at=_now() + timedelta(minutes=RESET_MINUTES)))
    base = (os.getenv("PUBLIC_BASE_URL") or f"https://{os.getenv('DOMAIN', 'localhost')}").rstrip("/")
    event = outbox.add(db, "email", f"password-reset:{_sha(token)[:32]}", {
        "to": user.email, "subject": "Reset your Saarthi password",
        "body": (f"Use this link to choose a new password:\n{base}/reset-password#token={token}\n\n"  # fragment: never sent to a server
                 "It works once and expires in one hour. If you did not ask for this, you can ignore this email.\n")})
    db.commit()
    background.add_task(outbox.dispatch, event.id)  # after the response, so timing does not reveal who has an account
    return answer


@router.post("/auth/password/reset", response_model=MessageResponse, dependencies=[Depends(account_rate_limit)])
def reset_password(payload: PasswordResetIn, db: Session = Depends(get_db)) -> MessageResponse:
    row = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == _sha(payload.token), PasswordResetToken.purpose == "reset").with_for_update())
    user = db.get(User, row.user_id) if row else None
    if row is None or user is None or row.used_at is not None or row.expires_at <= _now() or not user.is_active:
        raise HTTPException(status_code=410, detail="This link has expired or was already used. Please ask for a new one.")
    _set_password(db, user, payload.new_password, "account.password_reset")
    user.email_verified_at = user.email_verified_at or _now()  # they read an email sent there
    db.commit()
    return MessageResponse(message="Your password has been changed. Please log in.")


# ---------- a client's own data ----------

@router.get("/client/export", dependencies=[Depends(client_rate_limit)])
def export_my_data(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> JSONResponse:
    """Everything the client wrote or can see. Their therapist's own clinical records are not included, and the file says so."""
    def iso(value: Any) -> str | None:
        return value.isoformat() if value is not None else None

    with system_privileges(db):  # sessions at an unlisted practice are still the client's; every query below filters on their id
        sessions = db.execute(select(Booking, AvailabilitySlot, User.name, Practice.name)
                              .join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id)
                              .join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id)
                              .join(User, User.id == TherapistProfile.user_id).outerjoin(Practice, Practice.id == Booking.practice_id)
                              .where(Booking.client_id == user.id).order_by(AvailabilitySlot.starts_at)).all()
        programmes = db.execute(select(ProgrammeMember, Programme.company).join(Programme, Programme.id == ProgrammeMember.programme_id).where(ProgrammeMember.client_id == user.id)).all()
    exercises = db.execute(select(Assignment, func.coalesce(Exercise.title_en, "Task from your therapist")).outerjoin(Exercise, Exercise.id == Assignment.exercise_id)
                           .where(Assignment.client_id == user.id).order_by(Assignment.id)).all()
    checkins = db.execute(select(Checkin, func.coalesce(Exercise.title_en, "Task from your therapist")).join(Assignment, Assignment.id == Checkin.assignment_id)
                          .outerjoin(Exercise, Exercise.id == Assignment.exercise_id).where(Assignment.client_id == user.id).order_by(Checkin.id)).all()
    pref, contact = db.get(ReminderPreference, user.id), preference(db, user.id)
    body = {
        "about": "Your data from Saarthi. Notes, plans and other clinical records your therapist keeps are not in this file; ask your therapist for those.",
        "exported_at": iso(_now()),
        "account": {"name": user.name, "email": user.email, "language": user.language, "created_at": iso(user.created_at)},
        "sessions": [{"starts_at": iso(s.starts_at), "ends_at": iso(s.ends_at), "status": b.status, "therapist": t, "practice": p}
                     for b, s, t, p in sessions],
        "intake_answers": [{"submitted_at": iso(r.submitted_at), "answers": {next((q["label"] for q in r.questions_json or [] if q["id"] == k), k): v for k, v in r.answers_json.items()}} for r in db.scalars(
            select(IntakeResponse).where(IntakeResponse.client_id == user.id).order_by(IntakeResponse.id))],
        "mood_checkins": [{"date": iso(r.entry_date), "mood": r.mood, "sleep_hours": r.sleep_hours, "note": r.note} for r in db.scalars(
            select(MoodCheckin).where(MoodCheckin.client_id == user.id).order_by(MoodCheckin.entry_date))],
        "journal": [{"written_at": iso(r.created_at), "text": r.text, "shared_with_therapist": r.shared} for r in db.scalars(
            select(JournalEntry).where(JournalEntry.client_id == user.id).order_by(JournalEntry.id))],
        "exercises": [{"title": a.title or title, "status": a.status, "assigned_at": iso(a.created_at)} for a, title in exercises],
        "exercise_checkins": [{"exercise": title, "completed_at": iso(c.completed_at), "responses": c.responses_json, "therapist_feedback": c.feedback} for c, title in checkins],
        "assessments": [{"type": r.type, "total": r.total, "taken_at": iso(r.taken_at)} for r in db.scalars(
            select(Assessment).where(Assessment.client_id == user.id).order_by(Assessment.taken_at))],
        "consents": [{"kind": r.kind, "version": r.version, "granted": r.granted, "at": iso(r.created_at)} for r in db.scalars(
            select(ConsentRecord).where(ConsentRecord.user_id == user.id).order_by(ConsentRecord.id))],
        "reviews": [{"stars": r.stars, "text": r.text, "status": r.status, "written": iso(r.created_at)} for r in db.scalars(select(Review).where(Review.client_id == user.id))],
        "files": [{"name": f.filename, "from": "you" if f.sender == "client" else "therapist", "bytes": f.size, "sent_at": iso(f.created_at),
                   "download": f"/api/messages/{f.therapist_user_id}/files/{f.id}"} for f in db.scalars(select(MessageFile).where(MessageFile.client_id == user.id).order_by(MessageFile.id))],
        "messages": [{"from": "you" if m.sender == "client" else "therapist", "text": m.text, "sent_at": iso(m.created_at)} for m in db.scalars(
            select(Message).where(Message.client_id == user.id).order_by(Message.id))],
        "invoices": [{"number": i.number, "for": i.description, "total_rupees": i.total / 100, "refunded_rupees": i.refunded / 100, "status": i.status, "sent_at": iso(i.created_at)} for i in db.scalars(
            select(Invoice).where(Invoice.client_id == user.id).order_by(Invoice.id))],
        "packages": [{"title": p.title, "sessions": p.sessions, "used": p.used, "use_by": iso(p.expires_on)} for p in db.scalars(
            select(ClientPackage).where(ClientPackage.client_id == user.id).order_by(ClientPackage.id))],
        "company_programmes": [{"company": company, "sessions_used": m.used, "joined": iso(m.joined_at)} for m, company in programmes],
        "session_checks": [{"for_the_session": c.agenda, "ratings_of_5": c.ratings, "comment": c.comment} for c in db.scalars(
            select(SessionCheck).where(SessionCheck.client_id == user.id).order_by(SessionCheck.id))],
        "groups": [{"title": title, "shown_name": m.shown_name, "status": m.status, "joined": iso(m.joined_at)} for m, title in db.execute(
            select(GroupMember, Group.title).join(Group, Group.id == GroupMember.group_id).where(GroupMember.client_id == user.id).order_by(GroupMember.id))],
        "waitlist": [{"days": w.days, "parts": w.parts, "since": iso(w.created_at)} for w in db.scalars(select(WaitlistEntry).where(WaitlistEntry.client_id == user.id))],
        "contact": {"phone": contact.phone if contact else None, "session_email": contact is None or contact.session_email,
                    "session_sms": bool(contact and contact.session_sms), "session_whatsapp": bool(contact and contact.session_whatsapp)},
        "reminders": {"daily_checkin": bool(pref and pref.daily_checkin), "exercise_nudges": bool(pref and pref.exercise_nudges)},
    }
    _audit(db, user, "account.export")
    db.commit()
    return JSONResponse(body, headers={"Content-Disposition": 'attachment; filename="saarthi-my-data.json"', "Cache-Control": "private, no-store"})
