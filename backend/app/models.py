from __future__ import annotations

import secrets
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.crypto import EncryptedJSON, EncryptedText
from backend.app.db import Base


class UtcDateTime(TypeDecorator):
    """For the older `timestamp without time zone` columns, which hold UTC. Values come back marked as UTC, so an API
    timestamp always carries its offset and a browser in India does not show it five and a half hours out."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value is not None and value.tzinfo else value

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        return value.replace(tzinfo=timezone.utc) if value is not None else None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UserRole(str):
    client = "client"
    therapist = "therapist"
    practice_owner = "practice_owner"
    admin = "admin"
    front_desk = "front_desk"  # a practice's receptionist: sessions, names and fees, never anything clinical


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default=UserRole.client)
    language: Mapped[str] = mapped_column(String(50), nullable=False, default="en")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_utcnow, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    # carried in every session token; raising it signs the person out everywhere
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    has_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")  # false: signs in with Google only

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None


class UserMfa(Base):
    """Two-step login with an authenticator app. It applies once `confirmed_at` is set."""

    __tablename__ = "user_mfa"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    secret: Mapped[str] = mapped_column(EncryptedText("user_mfa.secret"), nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_step: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)  # a code works once
    recovery_hashes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)


class UserIdentity(Base):
    """A sign-in account elsewhere (Google) that opens this one."""

    __tablename__ = "user_identities"
    __table_args__ = (UniqueConstraint("provider", "subject", name="uq_identity_subject"), UniqueConstraint("user_id", "provider", name="uq_identity_user"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class CalendarLink(Base):
    """A therapist's permission for Saarthi to use their Google Calendar (google_calendar.py)."""
    __tablename__ = "calendar_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    refresh_token: Mapped[str] = mapped_column(EncryptedText("calendar_links.refresh_token"), nullable=False)
    calendar_id: Mapped[str | None] = mapped_column(String(255), nullable=True)  # the calendar Saarthi made
    pushed: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # event id: [start, end], as Google has it
    tried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    broken: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class CalendarBusy(Base):
    """When a therapist is busy according to Google. Times only; replaced at every round."""
    __tablename__ = "calendar_busy"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PasswordResetToken(Base):
    """Single-use emailed link (reset a password, or confirm an address). Only a hash is stored; the token exists only in the email."""

    __tablename__ = "password_reset_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False, default="reset", server_default="reset")  # reset | verify
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class AccountDeletion(Base):
    """A request to delete an account, and later the marker that says how long clinical records about it are kept."""

    __tablename__ = "account_deletions"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    erase_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    records_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Practice(Base):
    __tablename__ = "practices"
    __table_args__ = (Index("uq_practices_live_domain", "custom_domain", unique=True, postgresql_where=text("domain_live_at IS NOT NULL")),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="draft", nullable=False)
    verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    page_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    # verification: `verified` (what public listings read) always follows verification_status
    verification_status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft", server_default="draft")
    reviewer_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # structured details the owner edits
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    approach: Mapped[str | None] = mapped_column(Text, nullable=True)
    specialisations: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    languages: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    session_formats: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    fee_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fee_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    hours: Mapped[str | None] = mapped_column(Text, nullable=True)
    years_operating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # how clients pay (billing.BillingDetails), and the number of the last invoice sent
    two_step_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")  # for the owner and every therapist
    billing: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    last_invoice: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    gateway: Mapped[dict | None] = mapped_column(EncryptedJSON("practices.gateway"), nullable=True)  # the practice's own payment keys (gateway.Keys)
    # editable page draft (AI proposes, the owner edits; publishing copies it into page_json)
    page_tagline: Mapped[str | None] = mapped_column(String(200), nullable=True)
    page_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_source: Mapped[str | None] = mapped_column(String(16), nullable=True)  # ai | edited | manual
    page_inputs: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    page_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # custom domain the owner confirmed (pointed at the Saarthi server; booking stays inside Saarthi)
    custom_domain: Mapped[str | None] = mapped_column(String(253), nullable=True, index=True)
    domain_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    domain_live_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # set once DNS proved it (sites.py)


class PracticeInvite(Base):
    """Therapist invitation. Only a hash of the single-use token is stored; the token itself exists only in the email."""

    __tablename__ = "practice_invites"
    __table_args__ = (UniqueConstraint("practice_id", "idempotency_key", name="uq_practice_invite_idempotency"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int] = mapped_column(ForeignKey("practices.id", ondelete="CASCADE"), nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", server_default="pending")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class PracticeStaff(Base):
    """Somebody at the front desk. Invited by the owner; removing them ends their access at once."""
    __tablename__ = "practice_staff"
    __table_args__ = (Index("uq_staff_user", "user_id", unique=True), Index("uq_staff_live_email", "practice_id", "email", unique=True, postgresql_where=text("status <> 'removed'")))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int] = mapped_column(ForeignKey("practices.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="invited")  # invited | active | removed
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class TherapistProfile(Base):
    __tablename__ = "therapist_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="CASCADE"), nullable=True, index=True)
    bio: Mapped[str] = mapped_column(Text, nullable=False, default="")
    approaches: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    languages: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    fee: Mapped[int | None] = mapped_column(Integer, nullable=True)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    credentials: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    years_experience: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    specialisations: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    verification_status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft", server_default="draft")
    reviewer_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # set when the practice owner removes them from the team: unlisted and unbookable, existing care is untouched
    left_practice_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TherapistEducation(Base):
    __tablename__ = "therapist_education"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    therapist_id: Mapped[int] = mapped_column(ForeignKey("therapist_profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    degree: Mapped[str] = mapped_column(String(150), nullable=False)
    institution: Mapped[str] = mapped_column(String(200), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)


class TherapistLicense(Base):
    __tablename__ = "therapist_licenses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    therapist_id: Mapped[int] = mapped_column(ForeignKey("therapist_profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    license_type: Mapped[str] = mapped_column(String(100), nullable=False)
    registration_body: Mapped[str] = mapped_column(String(150), nullable=False)
    registration_number: Mapped[str] = mapped_column(String(60), nullable=False)
    issue_year: Mapped[int] = mapped_column(Integer, nullable=False)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)


class VerificationDocument(Base):
    """Private credential file. owner_type/owner_id is polymorphic ('therapist' + therapist_profiles.id, 'practice' + practices.id);
    bytes live on a private volume under a random storage_key and are served only by an authenticated endpoint."""

    __tablename__ = "verification_documents"
    __table_args__ = (Index("ix_verification_documents_owner", "owner_type", "owner_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    owner_type: Mapped[str] = mapped_column(String(32), nullable=False)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False)
    doc_type: Mapped[str] = mapped_column(String(40), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class AvailabilitySlot(Base):
    __tablename__ = "availability_slots"
    __table_args__ = (UniqueConstraint("therapist_id", "starts_at", "ends_at", name="uq_availability_therapist_time"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    therapist_id: Mapped[int] = mapped_column(ForeignKey("therapist_profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # the therapist took this time off sale after someone had booked and cancelled it
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Booking(Base):
    __tablename__ = "bookings"
    # one live booking per slot; cancelled ones stay as history and free the slot
    __table_args__ = (Index("uq_bookings_live_slot", "availability_slot_id", unique=True, postgresql_where=text("status <> 'cancelled'")),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    availability_slot_id: Mapped[int] = mapped_column(ForeignKey("availability_slots.id", ondelete="CASCADE"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="confirmed")
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    client_package_id: Mapped[int | None] = mapped_column(ForeignKey("client_packages.id", ondelete="SET NULL", name="fk_bookings_client_package", use_alter=True), nullable=True)  # paid from this package
    programme_id: Mapped[int | None] = mapped_column(ForeignKey("programmes.id", ondelete="SET NULL", name="fk_bookings_programme"), nullable=True, index=True)  # paid by an employer
    room_token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, default=lambda: secrets.token_hex(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class IntakeForm(Base):
    __tablename__ = "intake_forms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    therapist_id: Mapped[int] = mapped_column(
        ForeignKey("therapist_profiles.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    fields_json: Mapped[list[dict]] = mapped_column(JSON, nullable=False, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class IntakeResponse(Base):
    __tablename__ = "intake_responses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), unique=True, nullable=False)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    answers_json: Mapped[dict] = mapped_column(EncryptedJSON("intake_responses.answers_json"), nullable=False, default=dict)
    questions_json: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)  # the form as it was then; None: sent before forms were kept
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class PendingAction(Base):
    __tablename__ = "pending_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(EncryptedJSON("pending_actions.payload", clear=("client_id",)), nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    decided_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_utcnow, nullable=False)
    # Clinical actions are decided by this therapist only; practice owners only see publish_page.
    assignee_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    step: Mapped[int] = mapped_column(Integer, nullable=False)
    tool: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str] = mapped_column(EncryptedText("agent_runs.summary"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_utcnow, nullable=False)
    agent: Mapped[str] = mapped_column(String(32), nullable=False, default="launch", server_default="launch")
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    input_short: Mapped[str | None] = mapped_column(EncryptedText("agent_runs.input_short"), nullable=True)
    tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    actor_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_utcnow, nullable=False)


class AuditSeal(Base):
    """One link of the chain that shows whether the audit log was changed (backend/app/audit.py)."""
    __tablename__ = "audit_seals"

    number: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    audit_id: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)  # no foreign key: a removed entry must show, not cascade
    key_id: Mapped[str] = mapped_column(String(12), nullable=False)
    mac: Mapped[str] = mapped_column(String(64), nullable=False)
    sealed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ContactMessage(Base):
    __tablename__ = "contact_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # the practice a visitor wrote to from its public page; NULL for the site's own contact form
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="CASCADE"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(EncryptedText("contact_messages.message"), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    high_priority: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    email_status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")  # pending | sent | failed | not_configured | skipped
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_utcnow, nullable=False)


EMBEDDING_DIM = 384


class KbDocument(Base):
    __tablename__ = "kb_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    approach: Mapped[str] = mapped_column(String(32), nullable=False)
    language: Mapped[str] = mapped_column(String(16), nullable=False)
    source_inspired_by: Mapped[str] = mapped_column(Text, nullable=False)
    licence: Mapped[str] = mapped_column(String(100), nullable=False, default="original, for demo")
    reviewed_by: Mapped[str] = mapped_column(String(150), nullable=False, default="UNREVIEWED")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class KbChunk(Base):
    __tablename__ = "kb_chunks"
    __table_args__ = (
        Index("ix_kb_chunks_approach_language", "approach", "language"),
        Index("ix_kb_chunks_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False, index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    approach: Mapped[str] = mapped_column(String(32), nullable=False)
    language: Mapped[str] = mapped_column(String(16), nullable=False)
    topic_tags: Mapped[list[str]] = mapped_column(ARRAY(String(64)), nullable=False, default=list)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    tsv: Mapped[str] = mapped_column(TSVECTOR, Computed("to_tsvector('english', text)", persisted=True))


class CaseMemoryChunk(Base):
    __tablename__ = "case_memory_chunks"
    __table_args__ = (
        Index("ix_case_memory_client_therapist", "client_id", "therapist_user_id"),
        Index("ix_case_memory_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    text: Mapped[str] = mapped_column(EncryptedText("case_memory_chunks.text"), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    tsv: Mapped[str] = mapped_column(TSVECTOR, nullable=False)  # keyed hashes of the words, see crypto.blind_tokens
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class TherapySession(Base):
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), unique=True, nullable=False)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    note_source: Mapped[str] = mapped_column(String(16), nullable=False, default="typed")
    raw_notes: Mapped[str] = mapped_column(EncryptedText("sessions.raw_notes"), nullable=False)
    structured_json: Mapped[dict | None] = mapped_column(EncryptedJSON("sessions.structured_json"), nullable=True)
    structured_status: Mapped[str] = mapped_column(String(16), nullable=False, default="none")
    risk_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class CasePlan(Base):
    __tablename__ = "case_plans"
    __table_args__ = (UniqueConstraint("client_id", "therapist_user_id", "version", name="uq_case_plan_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    approach: Mapped[str] = mapped_column(String(32), nullable=False)
    formulation_text: Mapped[str] = mapped_column(EncryptedText("case_plans.formulation_text"), nullable=False)
    goals_json: Mapped[list[dict]] = mapped_column(EncryptedJSON("case_plans.goals_json"), nullable=False, default=list)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    # approved AI draft, never merged into formulation_text
    update_notes: Mapped[str | None] = mapped_column(EncryptedText("case_plans.update_notes"), nullable=True)
    update_notes_approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    update_notes_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Assessment(Base):
    __tablename__ = "assessments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    recorded_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    type: Mapped[str] = mapped_column(String(8), nullable=False)
    item_scores: Mapped[list[int]] = mapped_column(EncryptedJSON("assessments.item_scores"), nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    language: Mapped[str] = mapped_column(String(5), nullable=False, default="en", server_default="en")  # the wording the client answered
    taken_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="normal")
    payload: Mapped[dict] = mapped_column(EncryptedJSON("alerts.payload"), nullable=False, default=dict)
    acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    # monitoring alerts only: "monitor:<client>:<date>:<type>"; risk alerts leave it NULL
    dedupe_key: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)


class CopilotBriefing(Base):
    __tablename__ = "copilot_briefings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    briefing_json: Mapped[dict] = mapped_column(EncryptedJSON("copilot_briefings.briefing_json"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class Exercise(Base):
    """Fixed, hand-written library. Hindi columns are nullable; English is the fallback."""
    __tablename__ = "exercises"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    kb_slug: Mapped[str | None] = mapped_column(String(120), nullable=True)
    title_en: Mapped[str] = mapped_column(String(255), nullable=False)
    template_en: Mapped[dict] = mapped_column(JSON, nullable=False)
    title_hi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    template_hi: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class Assignment(Base):
    __tablename__ = "assignments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # a library exercise, or a task the therapist wrote (title and instructions)
    exercise_id: Mapped[int | None] = mapped_column(ForeignKey("exercises.id", ondelete="RESTRICT"), nullable=True)
    title: Mapped[str | None] = mapped_column(EncryptedText("assignments.title"), nullable=True)
    instructions: Mapped[str | None] = mapped_column(EncryptedText("assignments.instructions"), nullable=True)
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    # unique: one approved release action creates at most one assignment; empty when the therapist assigned it directly
    pending_action_id: Mapped[int | None] = mapped_column(ForeignKey("pending_actions.id", ondelete="CASCADE"), unique=True, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="assigned")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class Checkin(Base):
    __tablename__ = "checkins"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    assignment_id: Mapped[int] = mapped_column(ForeignKey("assignments.id", ondelete="CASCADE"), nullable=False, index=True)
    responses_json: Mapped[dict] = mapped_column(EncryptedJSON("checkins.responses_json"), nullable=False, default=dict)
    flagged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    feedback: Mapped[str | None] = mapped_column(EncryptedText("checkins.feedback"), nullable=True)  # from the therapist, shown to the client
    feedback_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MoodCheckin(Base):
    """One row per client per day (upserted). The note is client free text and went through the safety check first."""
    __tablename__ = "mood_checkins"
    __table_args__ = (UniqueConstraint("client_id", "entry_date", name="uq_mood_client_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    mood: Mapped[int] = mapped_column(Integer, nullable=False)
    sleep_hours: Mapped[float] = mapped_column(Float, nullable=False)
    note: Mapped[str | None] = mapped_column(EncryptedText("mood_checkins.note"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class JournalEntry(Base):
    """Private by default; the therapist sees an entry only while shared is true."""
    __tablename__ = "journal_entries"
    __table_args__ = (UniqueConstraint("client_id", "idempotency_key", name="uq_journal_client_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    text: Mapped[str] = mapped_column(EncryptedText("journal_entries.text"), nullable=False)
    shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class Journey(Base):
    """A programme: ordered weekly steps. created_by NULL = shared library template; otherwise the authoring therapist."""
    __tablename__ = "journeys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    slug: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    title_en: Mapped[str] = mapped_column(String(200), nullable=False)
    title_hi: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class JourneyStep(Base):
    __tablename__ = "journey_steps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    journey_id: Mapped[int] = mapped_column(ForeignKey("journeys.id", ondelete="CASCADE"), nullable=False, index=True)
    week: Mapped[int] = mapped_column(Integer, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    exercise_id: Mapped[int] = mapped_column(ForeignKey("exercises.id", ondelete="RESTRICT"), nullable=False)
    text_en: Mapped[str] = mapped_column(String(400), nullable=False)
    text_hi: Mapped[str | None] = mapped_column(String(400), nullable=True)


class JourneyAssignment(Base):
    __tablename__ = "journey_assignments"
    __table_args__ = (UniqueConstraint("client_id", "idempotency_key", name="uq_journey_assignment_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    journey_id: Mapped[int] = mapped_column(ForeignKey("journeys.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    started_on: Mapped[date] = mapped_column(Date, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class JourneyStepProgress(Base):
    __tablename__ = "journey_step_progress"
    __table_args__ = (UniqueConstraint("assignment_id", "step_id", name="uq_journey_progress"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    assignment_id: Mapped[int] = mapped_column(ForeignKey("journey_assignments.id", ondelete="CASCADE"), nullable=False, index=True)
    step_id: Mapped[int] = mapped_column(ForeignKey("journey_steps.id", ondelete="CASCADE"), nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ReminderPreference(Base):
    """Off by default: a row only exists once the client opts in or out."""
    __tablename__ = "reminder_preferences"

    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    daily_checkin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    exercise_nudges: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ReminderLog(Base):
    """One row per send; the unique key makes every send idempotent."""
    __tablename__ = "reminder_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ContactPreference(Base):
    """How someone wants to hear about their sessions. No row means email only."""
    __tablename__ = "contact_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    session_email: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    session_sms: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    session_whatsapp: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    phone: Mapped[str | None] = mapped_column(EncryptedText("contact_preferences.phone"), nullable=True)
    phone_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    code_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PushSubscription(Base):
    """A browser that may show notifications. Nothing is ever sent in the push itself, so no encryption keys are kept."""
    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    endpoint: Mapped[str] = mapped_column(String(1000), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class LlmUsage(Base):
    """Daily token usage per practice, agent and model. Counts only: never prompts, replies or user text.
    practice_id 0 means the call had no practice scope. Source of truth for budgets; Redis counters are a cache of it."""
    __tablename__ = "llm_usage"
    __table_args__ = (UniqueConstraint("day", "practice_id", "agent", "model", name="uq_llm_usage_day_practice_agent_model"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    practice_id: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    agent: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    tokens_in: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    tokens_out: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)


class Job(Base):
    """A background job. Postgres is the source of truth for status; Arq/Redis only delivers it.
    payload holds identifiers and small flags only (enforced in jobs.enqueue): handlers load any content from the database."""
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    kind: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued", server_default="queued", index=True)
    practice_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True, unique=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_tries: Mapped[int] = mapped_column(Integer, nullable=False, default=5, server_default="5")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dead_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OutboxEvent(Base):
    """Something that must leave the system (email, DNS write). Written in the same transaction as the change that
    caused it, then sent after commit; a relay retries what a crash or outage left behind. Payloads (message bodies,
    one-time links) are scrubbed as soon as the event reaches a final state."""
    __tablename__ = "outbox_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", server_default="pending", index=True)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    ref_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ref_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    auto_retry: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_tries: Mapped[int] = mapped_column(Integer, nullable=False, default=6, server_default="6")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ConsentRecord(Base):
    """What a client agreed to, and when. Rows are only ever added; the newest one for a kind counts."""
    __tablename__ = "consent_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[str] = mapped_column(String(16), nullable=False)
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class CallSession(Base):
    """Attendance of an online session. No media is stored here."""
    __tablename__ = "call_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), unique=True, nullable=False)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    client_joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    therapist_joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SessionRecording(Base):
    """The note-taker's work on one session. The audio is encrypted on disk and deleted once it has been transcribed; the
    transcript and draft are deleted once the therapist has accepted or discarded them."""
    __tablename__ = "session_recordings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), unique=True, nullable=False)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # requested | declined | recording | processing | ready | failed | withdrawn | accepted | discarded
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="requested")
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    consented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    consent_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    parts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    transcript: Mapped[list | None] = mapped_column(EncryptedJSON("session_recordings.transcript"), nullable=True)
    draft_json: Mapped[dict | None] = mapped_column(EncryptedJSON("session_recordings.draft_json"), nullable=True)
    draft_note: Mapped[str | None] = mapped_column(String(200), nullable=True)  # why there is no draft, or what it leaves out
    risk_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ScreeningRequest(Base):
    """A questionnaire a therapist asked for. Open until `assessment_id` points at the completed one."""
    __tablename__ = "screening_requests"
    __table_args__ = (Index("uq_screening_open", "client_id", "therapist_user_id", "type", unique=True, postgresql_where=text("assessment_id IS NULL")),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(8), nullable=False)
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    assessment_id: Mapped[int | None] = mapped_column(ForeignKey("assessments.id", ondelete="CASCADE"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class Message(Base):
    """One message between a client and their therapist. The pair is the thread."""
    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("client_id", "therapist_user_id", "sender", "client_key", name="uq_message_once"),
                      Index("ix_messages_thread", "client_id", "therapist_user_id", "id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    sender: Mapped[str] = mapped_column(String(16), nullable=False)  # client | therapist
    text: Mapped[str] = mapped_column(EncryptedText("messages.text"), nullable=False)
    flagged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    client_key: Mapped[str] = mapped_column(String(64), nullable=False)  # chosen by the browser, so a retry never sends twice
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Notification(Base):
    """"Something is waiting for you": a kind and where to find it, never any clinical text."""
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    link: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Invoice(Base):
    """A session fee. `issuer` is a copy of the practice's details on the day, so an old invoice never changes. Amounts are in paise."""
    __tablename__ = "invoices"
    __table_args__ = (UniqueConstraint("practice_id", "number", name="uq_invoice_number"),
                      UniqueConstraint("therapist_user_id", "client_key", name="uq_invoice_once"),
                      Index("uq_invoice_live_booking", "booking_id", unique=True, postgresql_where=text("status <> 'void'")),
                      CheckConstraint("subtotal > 0 AND tax >= 0 AND total = subtotal + tax", name="ck_invoice_amounts"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    booking_id: Mapped[int | None] = mapped_column(ForeignKey("bookings.id", ondelete="SET NULL"), nullable=True)
    number: Mapped[str] = mapped_column(String(24), nullable=False)
    description: Mapped[str] = mapped_column(EncryptedText("invoices.description"), nullable=False)
    subtotal: Mapped[int] = mapped_column(Integer, nullable=False)
    tax_percent: Mapped[Decimal] = mapped_column(Numeric(4, 2), nullable=False, default=0, server_default="0")
    tax: Mapped[int] = mapped_column(Integer, nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    issuer: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # due | reported | paid | void | refunded
    refunded: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")  # paise given back so far
    method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    reference: Mapped[str | None] = mapped_column(String(40), nullable=True)
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    client_key: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OnlinePayment(Base):
    """One hosted payment page opened for an invoice at the practice's payment provider."""
    __tablename__ = "online_payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_ref: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    url: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")  # open | paid | closed
    payment_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class Refund(Base):
    """Money given back. `sending` that never becomes `done` means the provider did not answer: a person has to look."""
    __tablename__ = "refunds"
    __table_args__ = (UniqueConstraint("invoice_id", "client_key", name="uq_refund_once"), CheckConstraint("amount > 0", name="ck_refund_amount"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # sending | done | failed
    client_key: Mapped[str] = mapped_column(String(64), nullable=False)
    sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")  # unused package sessions taken back with it
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class TherapistTimeOff(Base):
    """Days, in Indian time, on which weekly hours never open slots."""
    __tablename__ = "therapist_time_off"
    __table_args__ = (CheckConstraint("last_day >= first_day", name="ck_time_off_order"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    first_day: Mapped[date] = mapped_column(Date, nullable=False)
    last_day: Mapped[date] = mapped_column(Date, nullable=False)


class SessionPackage(Base):
    """Several sessions sold together. Changing or withdrawing one never touches packages already bought."""
    __tablename__ = "session_packages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(100), nullable=False)
    sessions: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[int] = mapped_column(Integer, nullable=False)  # paise, before tax
    valid_days: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ClientPackage(Base):
    """A package someone bought. It can be used once its invoice is paid, until `expires_on`."""
    __tablename__ = "client_packages"
    __table_args__ = (CheckConstraint("used >= 0 AND used <= sessions", name="ck_client_package_used"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), nullable=True, unique=True)  # None: paid before they joined Saarthi
    title: Mapped[str] = mapped_column(String(100), nullable=False)
    sessions: Mapped[int] = mapped_column(Integer, nullable=False)
    used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_on: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class Programme(Base):
    """An employer pays a practice for its staff's sessions. The practice owner runs it and never learns who joined."""
    __tablename__ = "programmes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int] = mapped_column(ForeignKey("practices.id", ondelete="CASCADE"), nullable=False, index=True)
    company: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    sessions_each: Mapped[int] = mapped_column(Integer, nullable=False)
    people: Mapped[int] = mapped_column(Integer, nullable=False)  # the most who can join
    price: Mapped[int] = mapped_column(Integer, nullable=False)  # paise for each session, before tax
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)
    report_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class PracticePlan(Base):
    """What a practice has from Saarthi (plans.py). Made the first time plans are looked at, which starts the trial."""
    __tablename__ = "practice_plans"

    practice_id: Mapped[int] = mapped_column(ForeignKey("practices.id", ondelete="CASCADE"), primary_key=True)
    plan: Mapped[str] = mapped_column(String(16), nullable=False, default="starter")  # the last one paid for
    trial_until: Mapped[date] = mapped_column(Date, nullable=False)
    paid_until: Mapped[date | None] = mapped_column(Date, nullable=True)


class PlanPayment(Base):
    __tablename__ = "plan_payments"
    __table_args__ = (Index("uq_plan_payment_waiting", "practice_id", unique=True, postgresql_where=text("status = 'waiting'")),
                      Index("uq_plan_payment_reference", "reference", unique=True, postgresql_where=text("status <> 'declined'")),
                      CheckConstraint("amount > 0 AND months > 0", name="ck_plan_payment_amount"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int] = mapped_column(ForeignKey("practices.id", ondelete="CASCADE"), nullable=False, index=True)
    plan: Mapped[str] = mapped_column(String(16), nullable=False)
    months: Mapped[int] = mapped_column(Integer, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)  # paise
    reference: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="waiting")  # waiting | confirmed | declined
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    covers_until: Mapped[date | None] = mapped_column(Date, nullable=True)


class ProgrammeInvoice(Base):
    """What a company owes for finished months of its programme (programme_billing.py). Paise."""
    __tablename__ = "programme_invoices"
    __table_args__ = (UniqueConstraint("practice_id", "number", name="uq_programme_invoice_number"),
                      Index("uq_programme_invoice_live", "programme_id", "first_month", unique=True, postgresql_where=text("status <> 'void'")),
                      CheckConstraint("subtotal > 0 AND tax >= 0 AND total = subtotal + tax", name="ck_programme_invoice_amounts"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int] = mapped_column(ForeignKey("practices.id", ondelete="CASCADE"), nullable=False, index=True)
    programme_id: Mapped[int] = mapped_column(ForeignKey("programmes.id", ondelete="CASCADE"), nullable=False, index=True)
    number: Mapped[str] = mapped_column(String(32), nullable=False)
    first_month: Mapped[str] = mapped_column(String(7), nullable=False)  # 2027-01
    last_month: Mapped[str] = mapped_column(String(7), nullable=False)
    sessions: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    subtotal: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tax_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    tax: Mapped[int] = mapped_column(BigInteger, nullable=False)
    total: Mapped[int] = mapped_column(BigInteger, nullable=False)
    issuer: Mapped[dict] = mapped_column(JSON, nullable=False)
    bill_to: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="due")  # due | reported | paid | void
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    token: Mapped[str] = mapped_column(EncryptedText("programme_invoices.token"), nullable=False)  # the owner can copy the link again
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    reference: Mapped[str | None] = mapped_column(String(40), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ProgrammeMember(Base):
    __tablename__ = "programme_members"
    __table_args__ = (UniqueConstraint("programme_id", "client_id", name="uq_programme_member"), CheckConstraint("used >= 0", name="ck_programme_member_used"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    programme_id: Mapped[int] = mapped_column(ForeignKey("programmes.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class SessionCheck(Base):
    """Around one session: what the client wants to use it for, and how it was for them."""
    __tablename__ = "session_checks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False, unique=True)
    agenda: Mapped[str | None] = mapped_column(EncryptedText("session_checks.agenda"), nullable=True)
    ratings: Mapped[list[int] | None] = mapped_column(EncryptedJSON("session_checks.ratings"), nullable=True)
    comment: Mapped[str | None] = mapped_column(EncryptedText("session_checks.comment"), nullable=True)
    rated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CareShare(Base):
    """A copy of the parts of their record a client chose to show someone, opened with a link and a PIN until it expires."""
    __tablename__ = "care_shares"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    label: Mapped[str] = mapped_column(EncryptedText("care_shares.label"), nullable=False)  # who it is for, in the client's words
    record: Mapped[dict[str, Any]] = mapped_column(EncryptedJSON("care_shares.record"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    pin_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    wrong_pins: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    opened: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ClientInvite(Base):
    """A therapist's existing client, asked to continue in Saarthi. Nothing links the two until the client accepts."""
    __tablename__ = "client_invites"
    __table_args__ = (UniqueConstraint("therapist_user_id", "email", name="uq_client_invite_once"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    accepted_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(EncryptedText("client_invites.name"), nullable=False)
    sessions_paid: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # pending | accepted | declined
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class Group(Base):
    """A therapist-led group that meets several times. Joining one does not make someone the therapist's individual client."""
    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(String(1000), nullable=False)
    language: Mapped[str] = mapped_column(String(5), nullable=False)  # en | hi
    place: Mapped[str | None] = mapped_column(String(200), nullable=True)  # None: online, in Saarthi
    capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    fee: Mapped[int] = mapped_column(Integer, nullable=False)  # paise for the whole group, before tax
    open: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class GroupMeeting(Base):
    __tablename__ = "group_meetings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class GroupMember(Base):
    __tablename__ = "group_members"
    __table_args__ = (UniqueConstraint("group_id", "client_id", name="uq_group_member"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True)
    shown_name: Mapped[str] = mapped_column(EncryptedText("group_members.shown_name"), nullable=False)  # all that other members see
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # joined | left | removed
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class WaitlistEntry(Base):
    """A client waiting for a free time with one therapist. Deleted when they book or stop waiting."""
    __tablename__ = "waitlist_entries"
    __table_args__ = (UniqueConstraint("client_id", "therapist_user_id", name="uq_waitlist_once"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    days: Mapped[list[int]] = mapped_column(JSON, nullable=False)  # 0 is Monday; empty: any day
    parts: Mapped[list[Any]] = mapped_column(JSON, nullable=False)  # morning | afternoon | evening; empty: any time
    known_slots: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)  # free times they have already been told about
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class Resource(Base):
    """An article or link a therapist keeps for their clients, or publishes on the practice page."""
    __tablename__ = "resources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    summary: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    language: Mapped[str] = mapped_column(String(5), nullable=False)
    topic: Mapped[str] = mapped_column(String(30), nullable=False)
    public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ResourceShare(Base):
    __tablename__ = "resource_shares"
    __table_args__ = (UniqueConstraint("resource_id", "client_id", "therapist_user_id", name="uq_resource_share"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resources.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class Review(Base):
    """What a client thought of working with a therapist. Private to the two of them unless the client asks for it to be public
    and an admin has checked it; even then it carries no name."""
    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("client_id", "therapist_user_id", name="uq_review_once"), CheckConstraint("stars BETWEEN 1 AND 5", name="ck_review_stars"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    stars: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(EncryptedText("reviews.text"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)  # private | waiting | published | declined
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class MessageFile(Base):
    """A file sent with a message. The bytes are encrypted on the private uploads volume."""
    __tablename__ = "message_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    practice_id: Mapped[int | None] = mapped_column(ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, unique=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    therapist_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    sender: Mapped[str] = mapped_column(String(16), nullable=False)
    filename: Mapped[str] = mapped_column(EncryptedText("message_files.filename"), nullable=False)
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


from backend.app import tenancy  # noqa: E402  (registers the practice_id default on tenant tables)

tenancy.install(Base)
