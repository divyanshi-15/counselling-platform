"""Tenancy: which practice owns a row (docs/adr/0003).

A practice is the tenant. Rows created by or for a therapist are tagged with that therapist's practice when they are
inserted; rows a client writes themselves (mood, journal) carry the practice of the client's treating therapist. Clients
are global users who may see several practices, so their own rows stay reachable by client id; practice_id is what keeps
one practice from reading another's. A row is untagged (NULL) only when no practice is involved, for example an
independent therapist or a client with no therapist yet.

Every table must be classified here. tests/test_tenancy.py fails for a table that is neither tenant-scoped nor exempt,
so a new table cannot be added without deciding who owns its rows."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.engine import Connection

Resolver = Callable[[Connection, Any], int | None]


def _scalar(conn: Connection, sql: str, **params: Any) -> int | None:
    value = conn.execute(text(sql), params).scalar()
    return int(value) if value is not None else None


def _profile_practice_by_user(conn: Connection, user_id: int | None) -> int | None:
    return None if user_id is None else _scalar(conn, "SELECT practice_id FROM therapist_profiles WHERE user_id = :v", v=user_id)


def _profile_practice_by_id(conn: Connection, profile_id: int | None) -> int | None:
    return None if profile_id is None else _scalar(conn, "SELECT practice_id FROM therapist_profiles WHERE id = :v", v=profile_id)


def _parent_practice(table: str, column: str) -> Resolver:
    def resolve(conn: Connection, row: Any) -> int | None:
        parent_id = getattr(row, column)
        return None if parent_id is None else _scalar(conn, f"SELECT practice_id FROM {table} WHERE id = :v", v=parent_id)
    return resolve


def _client_practice(conn: Connection, client_id: int | None) -> int | None:
    """The practice of the client's treating therapist: the latest case plan, else the latest booking."""
    if client_id is None:
        return None
    return _scalar(conn, """SELECT COALESCE(
        (SELECT practice_id FROM case_plans WHERE client_id = :c AND practice_id IS NOT NULL ORDER BY id DESC LIMIT 1),
        (SELECT practice_id FROM bookings WHERE client_id = :c AND practice_id IS NOT NULL ORDER BY id DESC LIMIT 1))""", c=client_id)


def _by_therapist_user(conn: Connection, row: Any) -> int | None:
    return _profile_practice_by_user(conn, row.therapist_user_id)


def _by_profile_id(conn: Connection, row: Any) -> int | None:
    return _profile_practice_by_id(conn, row.therapist_id)


def _document(conn: Connection, row: Any) -> int | None:
    if row.owner_type == "practice":
        return int(row.owner_id)
    return _profile_practice_by_id(conn, row.owner_id)


def _assessment(conn: Connection, row: Any) -> int | None:
    return _profile_practice_by_user(conn, row.recorded_by) or _client_practice(conn, row.client_id)


# table -> how to find the owning practice when a row is inserted without one
TENANT_TABLES: dict[str, Resolver] = {
    "therapist_education": _by_profile_id,
    "therapist_licenses": _by_profile_id,
    "verification_documents": _document,
    "availability_slots": _by_profile_id,
    "intake_forms": _by_profile_id,
    "bookings": _parent_practice("availability_slots", "availability_slot_id"),
    "intake_responses": _parent_practice("bookings", "booking_id"),
    "case_memory_chunks": _by_therapist_user,
    "sessions": _by_therapist_user,
    "case_plans": _by_therapist_user,
    "assessments": _assessment,
    "alerts": _by_therapist_user,
    "copilot_briefings": _by_therapist_user,
    "assignments": _by_therapist_user,
    "checkins": _parent_practice("assignments", "assignment_id"),
    "journeys": lambda conn, row: _profile_practice_by_user(conn, row.created_by),
    "journey_steps": _parent_practice("journeys", "journey_id"),
    "journey_assignments": _by_therapist_user,
    "journey_step_progress": _parent_practice("journey_assignments", "assignment_id"),
    "screening_requests": _by_therapist_user,
    "messages": _by_therapist_user,
    "invoices": _by_therapist_user,
    "online_payments": _by_therapist_user,
    "refunds": _by_therapist_user,
    "session_packages": _by_therapist_user,
    "client_packages": _by_therapist_user,
    "client_invites": _by_therapist_user,
    "session_checks": _by_therapist_user,
    "care_shares": lambda conn, row: _client_practice(conn, row.client_id),
    "programme_members": _parent_practice("programmes", "programme_id"),
    "groups": _by_therapist_user,
    "group_meetings": _by_therapist_user,
    "group_members": _by_therapist_user,
    "waitlist_entries": _by_therapist_user,
    "resources": _by_therapist_user,
    "resource_shares": _by_therapist_user,
    "reviews": _by_therapist_user,
    "therapist_time_off": _by_therapist_user,
    "message_files": _by_therapist_user,
    "call_sessions": _parent_practice("bookings", "booking_id"),
    "session_recordings": _parent_practice("bookings", "booking_id"),
    "mood_checkins": lambda conn, row: _client_practice(conn, row.client_id),
    "journal_entries": lambda conn, row: _client_practice(conn, row.client_id),
}

# Tables that already carried practice_id before M1-09 (they set it explicitly).
ALREADY_SCOPED = {"therapist_profiles", "practice_invites", "pending_actions", "agent_runs", "jobs", "llm_usage", "contact_messages", "programmes", "practice_staff", "programme_invoices", "practice_plans", "plan_payments"}

# Deliberately not tenant-scoped, with the reason.
EXEMPT_TABLES: dict[str, str] = {
    "users": "accounts are global; a person can be a client of several practices",
    "account_deletions": "belongs to a global account",
    "consent_records": "a client's own agreements; they apply to the account, not to one practice",
    "notifications": "belongs to a global account; holds a kind and a link, no content",
    "password_reset_tokens": "belongs to a global account; holds only a hash",
    "contact_preferences": "a person's own account settings",
    "push_subscriptions": "a person's own browsers; holds an address at the browser maker, no content",
    "user_mfa": "belongs to a global account",
    "user_identities": "belongs to a global account",
    "calendar_links": "belongs to a global account; the permission is stored encrypted",
    "calendar_busy": "belongs to a global account; times only",
    "practices": "the tenant itself",
    "audit_log": "platform audit trail, admin only",
    "audit_seals": "hashes over the audit trail, admin only",
    "kb_documents": "shared knowledge base (practice-specific content arrives with M2-11)",
    "kb_chunks": "shared knowledge base",
    "exercises": "shared exercise library",
    "reminder_preferences": "a client's own account settings",
    "reminder_log": "a client's own account settings",
    "outbox_events": "platform plumbing; payloads are scrubbed when final",
}


def install(base: Any) -> None:
    """Register the insert-time default on every tenant model."""
    for mapper in base.registry.mappers:
        table = mapper.local_table.name
        resolver = TENANT_TABLES.get(table)
        if resolver is None:
            continue

        def fill(mapper_: Any, connection: Connection, target: Any, resolver: Resolver = resolver) -> None:
            if getattr(target, "practice_id", None) is None:
                target.practice_id = resolver(connection, target)

        event.listen(mapper.class_, "before_insert", fill)
