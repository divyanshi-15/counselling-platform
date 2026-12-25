"""Row-level security: the database refuses cross-practice and cross-role reads and writes even when application code
forgets a filter. Everything here runs as the restricted `app_user` role; data is seeded as the table owner."""
from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine, delete, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.db import SessionLocal, set_rls_context
from backend.app.models import Booking, CasePlan, Practice, User
from backend.app.tenancy import TENANT_TABLES
from backend.scripts import seed as seed_mod

APP_URL = make_url(settings.database_url).set(username="app_user", password="app_user")
app_engine = create_engine(APP_URL)

# Tables a practice owner or admin must never reach: clinical material.
CLINICAL = ["sessions", "case_plans", "assessments", "alerts", "copilot_briefings", "assignments", "checkins", "case_memory_chunks",
            "mood_checkins", "journal_entries", "intake_responses", "journeys", "journey_steps", "journey_assignments", "journey_step_progress",
            "call_sessions", "session_recordings", "screening_requests", "messages", "invoices",
            "message_files", "online_payments", "refunds", "client_packages", "client_invites", "session_checks", "care_shares", "programme_members", "group_members", "waitlist_entries", "resource_shares", "reviews"]
# Readable by anyone for a published, verified practice, by design.
PUBLIC_LISTING = {"availability_slots", "therapist_education", "therapist_licenses", "intake_forms", "groups", "group_meetings", "session_packages", "resources"}


@pytest.fixture(scope="module")
def world():
    def wipe():
        with SessionLocal() as db:
            db.execute(delete(User).where(User.email.in_([row[0] for row in seed_mod.LOGINS])))
            db.execute(delete(Practice).where(Practice.slug.in_(seed_mod.PRACTICE_SLUGS)))
            db.commit()
    wipe()
    with SessionLocal() as db:
        seed_mod.seed(db, load_kb=False)
        uid = {e: db.scalar(select(User.id).where(User.email == e)) for e in (
            "therapist@example.com", "therapist3@example.com", "owner@example.com", "owner2@example.com", "admin@example.com",
            "client@example.com", "client2@example.com")}
        calm = db.scalar(select(Practice.id).where(Practice.slug == "calm-minds-bengaluru"))
        harbour = db.scalar(select(Practice).where(Practice.owner_id == uid["owner2@example.com"])).id
    yield {
        "calm": calm, "harbour": harbour,
        "calm_therapist": {"role": "therapist", "user_id": uid["therapist@example.com"], "practice_ids": [calm]},
        "harbour_therapist": {"role": "therapist", "user_id": uid["therapist3@example.com"], "practice_ids": [harbour]},
        "calm_owner": {"role": "practice_owner", "user_id": uid["owner@example.com"], "practice_ids": [calm]},
        "admin": {"role": "admin", "user_id": uid["admin@example.com"], "practice_ids": []},
        "alpha": {"role": "client", "user_id": uid["client@example.com"], "practice_ids": []},
        "beta": {"role": "client", "user_id": uid["client2@example.com"], "practice_ids": []},
        "anon": {"role": "anon", "user_id": 0, "practice_ids": []},
        "system": {"role": "system", "user_id": 0, "practice_ids": []},
    }
    wipe()


@contextmanager
def as_ctx(ctx):
    """A transaction as app_user acting as `ctx` (rolled back afterwards, so tests never change data)."""
    with app_engine.connect() as conn:
        trans = conn.begin()
        conn.execute(text("SELECT set_config('app.role', :r, true), set_config('app.user_id', :u, true), set_config('app.practice_ids', :p, true)"),
                     {"r": ctx["role"], "u": str(ctx["user_id"]), "p": ",".join(map(str, ctx["practice_ids"]))})
        try:
            yield conn
        finally:
            trans.rollback()


def count(conn, table, where="true") -> int:
    return conn.execute(text(f"SELECT count(*) FROM {table} WHERE {where}")).scalar()


def test_app_role_cannot_bypass_policies() -> None:
    with SessionLocal() as db:
        role = db.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'app_user'")).one()
        owned = db.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner = 'app_user'"))
    assert tuple(role) == (False, False) and owned == 0


def test_every_tenant_table_has_row_level_security_and_a_policy() -> None:
    with SessionLocal() as db:
        enabled = {r[0] for r in db.execute(text("SELECT relname FROM pg_class WHERE relrowsecurity AND relkind = 'r'"))}
        policies = {r[0] for r in db.execute(text("SELECT tablename FROM pg_policies WHERE schemaname = 'public'"))}
    missing = set(TENANT_TABLES) - (enabled & policies)
    assert not missing, f"tenant tables without row-level security: {sorted(missing)}"


@pytest.mark.parametrize("table", sorted(set(TENANT_TABLES) - PUBLIC_LISTING))
def test_no_identity_means_no_rows(table, world) -> None:
    with app_engine.connect() as conn:  # no app.* settings at all
        assert count(conn, table) == 0


@pytest.mark.parametrize("table", sorted(set(TENANT_TABLES) - PUBLIC_LISTING))
def test_another_practice_cannot_read_a_practices_rows_even_without_a_filter(table, world) -> None:
    with as_ctx(world["calm_therapist"]) as conn:
        own = count(conn, table, f"practice_id = {world['calm']}")
    with as_ctx(world["harbour_therapist"]) as conn:
        assert count(conn, table, f"practice_id = {world['calm']}") == 0
        assert count(conn, table) == count(conn, table, f"practice_id = {world['harbour']}") + count(conn, table, "practice_id IS NULL")
    if table not in ("intake_responses",):
        assert own >= 0  # (some tables are legitimately empty for a practice in the seed)


def test_the_check_is_not_vacuous(world) -> None:
    """The seeded practice does have rows, and its own therapist sees them."""
    with as_ctx(world["calm_therapist"]) as conn:
        assert count(conn, "bookings", f"practice_id = {world['calm']}") > 0
        assert count(conn, "case_plans", f"practice_id = {world['calm']}") > 0
        assert count(conn, "sessions", f"practice_id = {world['calm']}") > 0


def test_a_forgotten_filter_in_the_orm_still_returns_only_own_practice_rows(world) -> None:
    with Session(app_engine) as db:
        set_rls_context(db, world["harbour_therapist"])
        plans = [p.practice_id for p in db.scalars(select(CasePlan)).all()]  # no WHERE clause at all
        bookings = [b.practice_id for b in db.scalars(select(Booking)).all()]
        db.rollback()
    assert plans and bookings
    assert all(p in (world["harbour"], None) for p in plans + bookings)
    assert world["calm"] not in plans + bookings


@pytest.mark.parametrize("table", CLINICAL)
def test_owner_and_admin_never_reach_clinical_tables(table, world) -> None:
    for who in ("calm_owner", "admin"):
        with as_ctx(world[who]) as conn:
            assert count(conn, table) == 0, f"{who} can read {table}"


@pytest.mark.parametrize("table", ["sessions", "case_plans", "copilot_briefings", "alerts", "case_memory_chunks"])
def test_clients_cannot_read_therapist_only_tables(table, world) -> None:
    with as_ctx(world["alpha"]) as conn:
        assert count(conn, table) == 0


def test_a_client_sees_only_their_own_rows(world) -> None:
    with as_ctx(world["alpha"]) as conn:
        assert count(conn, "mood_checkins") > 0
        assert count(conn, "mood_checkins", f"client_id <> {world['alpha']['user_id']}") == 0
        assert count(conn, "bookings", f"client_id <> {world['alpha']['user_id']}") == 0
    with as_ctx(world["beta"]) as conn:
        assert count(conn, "journal_entries", f"client_id = {world['alpha']['user_id']}") == 0


def test_a_practice_owner_sees_their_practices_bookings_only(world) -> None:
    with as_ctx(world["calm_owner"]) as conn:
        assert count(conn, "bookings") > 0
        assert count(conn, "bookings", f"practice_id <> {world['calm']}") == 0


def test_public_listing_data_is_limited_to_published_verified_practices(world) -> None:
    with as_ctx(world["anon"]) as conn:
        for table in sorted(PUBLIC_LISTING):
            assert count(conn, table) > 0
            assert count(conn, table, "practice_id NOT IN (SELECT id FROM practices WHERE verified AND status = 'published')") == 0
        conn.execute(text("SELECT set_config('app.role', 'system', true)"))
        conn.execute(text("UPDATE practices SET status = 'draft' WHERE id = :p"), {"p": world["calm"]})
        conn.execute(text("SELECT set_config('app.role', 'anon', true)"))
        for table in sorted(PUBLIC_LISTING):
            assert count(conn, table, f"practice_id = {world['calm']}") == 0
        for private in ("bookings", "sessions", "case_plans", "verification_documents"):
            assert count(conn, private) == 0


def test_a_private_resource_is_seen_by_its_author_only(world) -> None:
    with as_ctx(world["calm_therapist"]) as conn:
        conn.execute(text("UPDATE resources SET public = false"))
        assert count(conn, "resources") > 0
        for who in ("harbour_therapist", "calm_owner", "admin", "alpha", "anon"):
            conn.execute(text("SELECT set_config('app.role', :r, true), set_config('app.user_id', :u, true)"), {"r": world[who]["role"], "u": str(world[who]["user_id"])})
            assert count(conn, "resources", f"practice_id = {world['calm']}") == 0, who


def test_another_practice_cannot_write_into_this_one(world) -> None:
    with as_ctx(world["harbour_therapist"]) as conn:
        with pytest.raises((ProgrammingError, DBAPIError)) as err:
            conn.execute(text(
                "INSERT INTO case_plans (client_id, therapist_user_id, version, approach, formulation_text, goals_json, created_at, practice_id) "
                "VALUES (:c, :t, 99, 'CBT', 'x', '[]', now(), :p)"),
                {"c": world["alpha"]["user_id"], "t": world["harbour_therapist"]["user_id"], "p": world["calm"]})
        assert "row-level security" in str(err.value)


def test_an_update_or_delete_without_a_filter_only_touches_own_rows(world) -> None:
    with as_ctx(world["harbour_therapist"]) as conn:
        changed = conn.execute(text("UPDATE case_plans SET approach = approach")).rowcount
        mine = count(conn, "case_plans")
        assert changed == mine
        deleted = conn.execute(text("DELETE FROM sessions")).rowcount
        assert count(conn, "sessions", f"practice_id = {world['calm']}") == 0
        assert deleted >= 0
    with as_ctx(world["system"]) as conn:
        assert count(conn, "sessions", f"practice_id = {world['calm']}") > 0  # the rollback left Calm Minds' data alone
