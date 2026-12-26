"""Account deletion (docs/adr/0007).

A person asks with their password. Upcoming sessions are cancelled at once, and for DELETION_GRACE_DAYS they can still log
in and change their mind. Then a job erases the account: name, email and password, and everything the person wrote for
themselves. Records a therapist has to keep (session notes, plans, scores, intake) stay for CLINICAL_RETENTION_DAYS under
"Former client", readable only by that therapist, and are then deleted too. 0 days deletes them straight away.

ON_ERASE says what happens to every column that points at a user. tests/test_erasure.py fails when a new table is missing."""
from __future__ import annotations

import logging
import os
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from backend.app import jobs, notetaker, outbox, packages
from backend.app.auth import get_current_user, hash_password, verify_password
from backend.app.billing import charge_late_cancellation, void_for_booking
from backend.app.bookings import CANCELLED, is_late, notify_change, session_time
from backend.app.care_record import delete_expired
from backend.app.db import Base, SessionLocal, get_db, system_privileges
from backend.app.groups import leave_groups
from backend.app.jobs import job_handler
from backend.app.messages import file_dir
from backend.app.models import (
    AccountDeletion,
    AuditLog,
    AvailabilitySlot,
    Booking,
    CareShare,
    ContactMessage,
    GroupMeeting,
    GroupMember,
    Job,
    MessageFile,
    PendingAction,
    Practice,
    PracticeInvite,
    PracticeStaff,
    Review,
    TherapistEducation,
    TherapistLicense,
    TherapistProfile,
    User,
    UserRole,
    VerificationDocument,
    WaitlistEntry,
)
from backend.app.ratelimit import account_rate_limit
from backend.app.reviews import recount
from backend.app.schemas import BaseModel

log = logging.getLogger(__name__)
router = APIRouter(tags=["accounts"])

DELETE = "delete"  # the person's own rows, erased with the account
KEEP = "keep"  # part of a clinical record, or needed to read one: deleted when the retention period ends
PROFILE = "profile"  # emptied by _erase_therapist

ON_ERASE: dict[tuple[str, str], str] = {
    ("password_reset_tokens", "user_id"): DELETE,
    ("user_mfa", "user_id"): DELETE,
    ("contact_preferences", "user_id"): DELETE,
    ("push_subscriptions", "user_id"): DELETE,
    ("user_identities", "user_id"): DELETE,
    ("calendar_links", "user_id"): DELETE,
    ("calendar_busy", "user_id"): DELETE,
    ("account_deletions", "user_id"): KEEP,
    ("practice_invites", "created_by"): KEEP,
    ("practice_invites", "accepted_user_id"): KEEP,
    ("practice_staff", "user_id"): DELETE,
    ("therapist_profiles", "user_id"): PROFILE,
    ("bookings", "client_id"): KEEP,
    ("bookings", "cancelled_by"): KEEP,
    ("intake_responses", "client_id"): KEEP,
    ("sessions", "client_id"): KEEP,
    ("sessions", "therapist_user_id"): KEEP,
    ("case_plans", "client_id"): KEEP,
    ("case_plans", "therapist_user_id"): KEEP,
    ("case_plans", "update_notes_approved_by"): KEEP,
    ("assessments", "client_id"): KEEP,
    ("assessments", "recorded_by"): KEEP,
    ("alerts", "client_id"): KEEP,
    ("consent_records", "user_id"): KEEP,
    ("notifications", "user_id"): DELETE,
    ("screening_requests", "client_id"): KEEP,  # goes with the assessments it asked for
    ("screening_requests", "therapist_user_id"): KEEP,
    ("invoices", "client_id"): KEEP,  # accounts have to be kept; the invoice shows no name once the account is erased
    ("invoices", "therapist_user_id"): KEEP,
    ("resource_shares", "client_id"): DELETE,
    ("resource_shares", "therapist_user_id"): DELETE,
    ("resources", "therapist_user_id"): DELETE,
    ("reviews", "client_id"): DELETE,  # the ratings are counted again in erase()
    ("reviews", "therapist_user_id"): DELETE,
    ("therapist_time_off", "therapist_user_id"): DELETE,
    ("message_files", "client_id"): KEEP,  # part of the thread, like the messages
    ("message_files", "therapist_user_id"): KEEP,
    ("group_members", "client_id"): DELETE,
    ("waitlist_entries", "client_id"): DELETE,
    ("waitlist_entries", "therapist_user_id"): DELETE,
    ("groups", "therapist_user_id"): DELETE,  # with their meetings and members; invoices stay
    ("group_meetings", "therapist_user_id"): DELETE,
    ("group_members", "therapist_user_id"): DELETE,
    ("online_payments", "client_id"): KEEP,
    ("online_payments", "therapist_user_id"): KEEP,
    ("refunds", "client_id"): KEEP,
    ("refunds", "therapist_user_id"): KEEP,
    ("client_invites", "accepted_user_id"): DELETE,
    ("session_checks", "client_id"): KEEP,  # part of the record of the session
    ("session_checks", "therapist_user_id"): KEEP,
    ("care_shares", "client_id"): DELETE,
    ("programme_members", "client_id"): DELETE,  # the sessions stay counted on the bookings
    ("client_invites", "therapist_user_id"): DELETE,
    ("client_packages", "client_id"): KEEP,
    ("client_packages", "therapist_user_id"): KEEP,
    ("session_packages", "therapist_user_id"): DELETE,  # an offer; packages already bought are separate rows
    ("messages", "client_id"): KEEP,  # what a client and therapist said to each other is part of the record
    ("messages", "therapist_user_id"): KEEP,
    ("call_sessions", "client_id"): KEEP,
    ("call_sessions", "therapist_user_id"): KEEP,
    ("session_recordings", "client_id"): DELETE,  # unaccepted transcripts and drafts; accepted ones live in the session notes
    ("session_recordings", "therapist_user_id"): DELETE,
    ("alerts", "therapist_user_id"): KEEP,
    # derived by software from the records above, so nothing is lost by erasing them
    ("case_memory_chunks", "client_id"): DELETE,
    ("case_memory_chunks", "therapist_user_id"): DELETE,
    ("copilot_briefings", "client_id"): DELETE,
    ("copilot_briefings", "therapist_user_id"): DELETE,
    ("agent_runs", "actor_user_id"): DELETE,
    # what the client wrote for themselves
    ("assignments", "client_id"): DELETE,  # and their check-ins
    ("mood_checkins", "client_id"): DELETE,
    ("journal_entries", "client_id"): DELETE,
    ("journey_assignments", "client_id"): DELETE,  # and their progress
    ("reminder_preferences", "client_id"): DELETE,
    ("reminder_log", "client_id"): DELETE,
    # a departing therapist's clients keep their homework and programmes
    ("assignments", "therapist_user_id"): KEEP,
    ("journeys", "created_by"): KEEP,
    ("journey_assignments", "therapist_user_id"): KEEP,
    ("pending_actions", "assignee_user_id"): KEEP,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def grace_days() -> float:
    return float(os.getenv("DELETION_GRACE_DAYS", "7"))


def retention_days() -> float:
    return float(os.getenv("CLINICAL_RETENTION_DAYS", "1095"))


class DeletionIn(BaseModel):
    password: str = Field(max_length=200)


class DeletionOut(BaseModel):
    requested: bool
    erase_after: datetime | None = None
    grace_days: float
    retention_days: float


def _status(row: AccountDeletion | None) -> DeletionOut:
    return DeletionOut(requested=row is not None, erase_after=row.erase_after if row else None, grace_days=grace_days(), retention_days=retention_days())


def _upcoming(db: Session, user: User) -> list[tuple[Booking, AvailabilitySlot, TherapistProfile]]:
    who = Booking.client_id == user.id if user.role == UserRole.client else TherapistProfile.user_id == user.id
    rows = db.execute(select(Booking, AvailabilitySlot, TherapistProfile).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id)
                      .join(TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id)
                      .where(who, Booking.status != CANCELLED, AvailabilitySlot.ends_at > _now())).all()
    return [(b, s, p) for b, s, p in rows]


def _blocker(db: Session, user: User) -> str | None:
    """People who depend on this account must be looked after first."""
    if user.role == UserRole.admin:
        return "Admin accounts are removed by another admin."
    if user.role == UserRole.therapist and _upcoming(db, user):
        return "You have upcoming sessions. Please hold or cancel them first, so no client is left waiting."
    if user.role == UserRole.therapist and db.scalar(select(GroupMeeting.id).join(GroupMember, GroupMember.group_id == GroupMeeting.group_id).where(
            GroupMeeting.therapist_user_id == user.id, GroupMeeting.cancelled_at.is_(None), GroupMeeting.ends_at > _now(), GroupMember.status == "joined").limit(1)):
        return "You have a group with members and upcoming meetings. Please hold or cancel the meetings first."
    if user.role == UserRole.practice_owner:
        team = db.scalar(select(func.count(TherapistProfile.id)).join(Practice, Practice.id == TherapistProfile.practice_id)
                         .where(Practice.owner_id == user.id, TherapistProfile.left_practice_at.is_(None)))
        if team:
            return "Your practice still has therapists. Please remove them from the team first."
    return None


@router.get("/account/deletion", response_model=DeletionOut)
def deletion_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> DeletionOut:
    return _status(db.get(AccountDeletion, user.id))


@router.post("/account/deletion", response_model=DeletionOut, dependencies=[Depends(account_rate_limit)])
def request_deletion(payload: DeletionIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> DeletionOut:
    if not user.has_password:
        raise HTTPException(status_code=409, detail="Set a password for your account first, then delete it")
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=403, detail="Your password is not correct")
    row = db.get(AccountDeletion, user.id)
    if row is not None:
        return _status(row)
    events: list[int] = []
    with system_privileges(db):
        reason = _blocker(db, user)
        if reason:
            raise HTTPException(status_code=409, detail=reason)
        now = _now()
        row = AccountDeletion(user_id=user.id, requested_at=now, erase_after=now + timedelta(days=grace_days()))
        db.add(row)
        for booking, slot, profile in _upcoming(db, user) if user.role == UserRole.client else []:
            db.refresh(booking, with_for_update=True)
            if slot.starts_at <= now or booking.status == CANCELLED:  # a session in progress is held as usual
                continue
            if is_late(slot):  # the same as cancelling this late: deleting an account is not a way around the fee
                charge_late_cancellation(db, booking, profile)
            else:
                void_for_booking(db, booking.id)
                packages.give_back(db, booking)
            booking.status, booking.cancelled_at, booking.cancelled_by = CANCELLED, now, user.id
            events += notify_change(db, booking, profile, "A counselling session was cancelled", f"The session on {session_time(slot)} was cancelled.",
                                    kind="session_cancelled", actor_id=user.id)
        if user.role == UserRole.client:
            leave_groups(db, user.id)
            db.execute(delete(WaitlistEntry).where(WaitlistEntry.client_id == user.id))
            db.execute(delete(CareShare).where(CareShare.client_id == user.id))  # links stop working now, not after the wait
        db.add(AuditLog(action="account.deletion_requested", actor_id=user.id, entity_type="user", entity_id=user.id, details={}))
        events.append(outbox.add(db, "email", f"account-deletion:{user.id}:{int(now.timestamp())}", {
            "to": user.email, "subject": "Your Saarthi account will be deleted",
            "body": (f"We received a request to delete your account. It will be erased after {row.erase_after.date().isoformat()}.\n\n"
                     "If you change your mind, or this was not you, log in before then, open your account page and choose to keep your account.\n")}).id)
        db.commit()
    for event_id in events:
        outbox.dispatch(event_id)
    return _status(row)


@router.delete("/account/deletion", response_model=DeletionOut)
def keep_account(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> DeletionOut:
    row = db.get(AccountDeletion, user.id)
    if row is not None:
        db.delete(row)
        db.add(AuditLog(action="account.deletion_withdrawn", actor_id=user.id, entity_type="user", entity_id=user.id, details={}))
        db.commit()
    return _status(None)


# ---------- the job ----------

def _erase_therapist(db: Session, user: User) -> list[str]:
    """Remove the public profile and credentials. The therapist's name stays on the records they wrote until those expire."""
    profile = db.scalar(select(TherapistProfile).where(TherapistProfile.user_id == user.id))
    if profile is None:
        return []
    docs = db.scalars(select(VerificationDocument).where(VerificationDocument.owner_type == "therapist", VerificationDocument.owner_id == profile.id)).all()
    files = [d.storage_key for d in docs]
    for doc in docs:
        db.delete(doc)
    db.execute(delete(TherapistEducation).where(TherapistEducation.therapist_id == profile.id))
    db.execute(delete(TherapistLicense).where(TherapistLicense.therapist_id == profile.id))
    db.execute(delete(AvailabilitySlot).where(AvailabilitySlot.therapist_id == profile.id,
                                              ~select(Booking.id).where(Booking.availability_slot_id == AvailabilitySlot.id).exists()))
    profile.bio, profile.credentials, profile.reviewer_note, profile.fee, profile.rating = "", "", None, None, None
    profile.approaches, profile.languages, profile.specialisations = [], [], []
    profile.years_experience, profile.review_count, profile.verified, profile.verification_status = 0, 0, False, "draft"
    profile.left_practice_at = profile.left_practice_at or _now()
    return files


def _erase_owner(db: Session, user: User) -> list[str]:
    files: list[str] = []
    for practice in db.scalars(select(Practice).where(Practice.owner_id == user.id)):
        docs = db.scalars(select(VerificationDocument).where(VerificationDocument.owner_type == "practice", VerificationDocument.owner_id == practice.id)).all()
        files += [d.storage_key for d in docs]
        for doc in docs:
            db.delete(doc)
        db.execute(delete(ContactMessage).where(ContactMessage.practice_id == practice.id))
        practice.status, practice.verified, practice.verification_status = "draft", False, "draft"
        practice.address = practice.custom_domain = practice.domain_confirmed_at = practice.domain_live_at = None
    return files


def erase(db: Session, user_id: int) -> bool:
    """Erase one account whose grace period is over. Safe to repeat."""
    row = db.scalar(select(AccountDeletion).where(AccountDeletion.user_id == user_id).with_for_update())
    user = db.get(User, user_id)
    if row is None or user is None or row.erased_at is not None or row.erase_after > _now():
        return False
    if role_blocks := _blocker(db, user) if user.role != UserRole.client else None:  # somebody booked, joined or stayed meanwhile: tried again on the next run
        log.warning("erasure of user %s postponed: %s", user_id, role_blocks)
        return False
    old_email, role = user.email, user.role
    files = _erase_therapist(db, user) if role == UserRole.therapist else _erase_owner(db, user) if role == UserRole.practice_owner else []
    notetaker.delete_audio_of(db, user_id)
    reviewed = db.scalars(select(Review.therapist_user_id).where(Review.client_id == user_id)).all()
    for (table, column), rule in ON_ERASE.items():
        if rule == DELETE:
            t = Base.metadata.tables[table]
            db.execute(delete(t).where(t.c[column] == user_id))
    for therapist in reviewed:
        recount(db, therapist)
    # drafts about the client; nothing else points at them once the assignments are gone
    db.execute(delete(PendingAction).where(PendingAction.payload["client_id"].as_integer() == user_id))
    db.execute(delete(Job).where(Job.user_id == user_id, Job.status.in_(("succeeded", "dead"))))
    db.execute(update(PracticeInvite).where(func.lower(PracticeInvite.email) == old_email.lower()).values(email=f"deleted-{user_id}@deleted.invalid"))
    db.execute(delete(PracticeStaff).where(PracticeStaff.email == old_email.lower()))  # an invitation nobody answered
    db.execute(delete(ContactMessage).where(func.lower(ContactMessage.email) == old_email.lower()))
    user.email, user.password_hash, user.is_active = f"deleted-{user_id}@deleted.invalid", hash_password(secrets.token_hex(32)), False
    user.token_version += 1
    user.bio = None
    if role != UserRole.therapist:
        user.name = "Former client" if role == UserRole.client else "Former member"
    row.erased_at, row.records_until = _now(), _now() + timedelta(days=retention_days())
    db.add(AuditLog(action="account.erased", actor_id=user_id, entity_type="user", entity_id=user_id, details={"role": str(role)}))
    db.commit()
    _delete_files(files)
    if retention_days() <= 0:
        purge_records(db, user_id)
    return True


def _delete_files(keys: list[str]) -> None:
    from backend.app.verification import upload_dir

    for key in keys:
        (upload_dir() / key).unlink(missing_ok=True)


def purge_records(db: Session, user_id: int) -> bool:
    """The retention period is over: remove the account row, and every remaining record with it."""
    row = db.get(AccountDeletion, user_id)
    if row is None or row.erased_at is None or row.records_until is None or row.records_until > _now():
        return False
    files = db.scalars(select(MessageFile.storage_key).where((MessageFile.client_id == user_id) | (MessageFile.therapist_user_id == user_id))).all()
    db.execute(delete(PendingAction).where(PendingAction.assignee_user_id == user_id))
    db.execute(delete(User).where(User.id == user_id))
    db.add(AuditLog(action="account.records_purged", actor_id=user_id, entity_type="user", entity_id=user_id, details={}))
    db.commit()
    for key in files:
        (file_dir() / key).unlink(missing_ok=True)
    return True


@job_handler("account.erase")
def erase_job(payload: dict) -> None:
    with SessionLocal() as db:
        erase(db, payload["user_id"]) or purge_records(db, payload["user_id"])


def enqueue_due(now: datetime | None = None) -> int:
    now = now or _now()
    with SessionLocal() as db:
        delete_expired(db)
        due = db.execute(select(AccountDeletion.user_id, AccountDeletion.erased_at).where(
            ((AccountDeletion.erased_at.is_(None)) & (AccountDeletion.erase_after <= now)) | (AccountDeletion.records_until <= now))).all()
    for user_id, erased_at in due:
        jobs.enqueue("account.erase", {"user_id": user_id}, idempotency_key=f"erase:{user_id}:{'purge' if erased_at else 'erase'}:{now.date().isoformat()}")
    return len(due)
