from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, delete, inspect, select, text

from backend.app import models  # noqa: F401
from backend.app.config import settings
from backend.app.db import Base, SessionLocal, engine
from backend.app.models import (
    Alert,
    Assignment,
    AvailabilitySlot,
    Booking,
    CasePlan,
    IntakeForm,
    JournalEntry,
    MoodCheckin,
    Practice,
    TherapistProfile,
    User,
)
from backend.app.tenancy import ALREADY_SCOPED, EXEMPT_TABLES, TENANT_TABLES
from backend.scripts import seed as seed_mod

# DDL and raw fixture rows need the table owner; the app role cannot (and must not) do either.
owner_engine = create_engine(settings.owner_database_url)


def test_every_table_is_classified() -> None:
    """A new table must say who owns its rows: tenant-scoped, already scoped, or exempt with a reason."""
    classified = set(TENANT_TABLES) | ALREADY_SCOPED | set(EXEMPT_TABLES)
    unclassified = set(Base.metadata.tables) - classified
    assert not unclassified, f"classify these tables in backend/app/tenancy.py: {sorted(unclassified)}"
    assert not (set(TENANT_TABLES) & set(EXEMPT_TABLES)) and not (ALREADY_SCOPED & set(EXEMPT_TABLES))
    assert not classified - set(Base.metadata.tables), "classification names a table that no longer exists"


def test_tenant_tables_have_an_indexed_practice_foreign_key() -> None:
    with engine.connect() as conn:
        inspector = inspect(conn)
        for table in TENANT_TABLES:
            columns = {c["name"]: c for c in inspector.get_columns(table)}
            assert "practice_id" in columns, table
            assert any(fk["constrained_columns"] == ["practice_id"] and fk["referred_table"] == "practices"
                       for fk in inspector.get_foreign_keys(table)), f"{table}: practice_id is not a foreign key to practices"
            assert any(ix["column_names"] == ["practice_id"] for ix in inspector.get_indexes(table)), f"{table}: practice_id is not indexed"


def test_exempt_tables_carry_no_practice_id() -> None:
    with engine.connect() as conn:
        inspector = inspect(conn)
        for table in EXEMPT_TABLES:
            assert "practice_id" not in {c["name"] for c in inspector.get_columns(table)}, f"{table} is exempt but has practice_id"


@pytest.fixture
def seeded():
    def wipe():
        with SessionLocal() as db:
            db.execute(delete(User).where(User.email.in_([row[0] for row in seed_mod.LOGINS])))
            db.execute(delete(Practice).where(Practice.slug.in_(seed_mod.PRACTICE_SLUGS)))
            db.commit()
    wipe()
    with SessionLocal() as db:
        seed_mod.seed(db, load_kb=False)
    yield
    wipe()


def test_rows_created_for_a_therapist_carry_that_therapists_practice(seeded) -> None:
    with SessionLocal() as db:
        calm = db.scalar(select(Practice.id).where(Practice.slug == "calm-minds-bengaluru"))
        therapist = db.scalar(select(User).where(User.email == "therapist@example.com"))
        alpha = db.scalar(select(User.id).where(User.email == "client@example.com"))
        for model in (AvailabilitySlot, IntakeForm, CasePlan, Assignment):
            col = getattr(model, "therapist_user_id", None)
            query = select(model).where(col == therapist.id) if col is not None else select(model).join(
                TherapistProfile, TherapistProfile.id == model.therapist_id).where(TherapistProfile.user_id == therapist.id)
            rows = db.scalars(query).all()
            assert rows, f"seed should give {model.__tablename__} rows for this therapist"
            assert {r.practice_id for r in rows} == {calm}, model.__tablename__
        booking = db.scalars(select(Booking).where(Booking.client_id == alpha)).first()
        assert booking.practice_id == calm
        alert = Alert(therapist_user_id=therapist.id, client_id=alpha, type="plateau", priority="normal", payload={})
        db.add(alert)
        db.flush()
        assert alert.practice_id == calm
        db.rollback()
        # a client's own rows carry the practice of their treating therapist
        for model in (MoodCheckin, JournalEntry):
            mine = db.scalars(select(model).where(model.client_id == alpha)).all()
            assert all(r.practice_id == calm for r in mine), model.__tablename__


def test_every_seeded_therapist_owned_row_is_tagged(seeded) -> None:
    """Only seeded rows are checked: other suites leave deliberately untagged rows in the shared test database."""
    with SessionLocal() as db:
        users = [r for (r,) in db.execute(select(User.id).where(User.email.in_([row[0] for row in seed_mod.LOGINS])))]
        profiles = [r for (r,) in db.execute(select(TherapistProfile.id).where(TherapistProfile.user_id.in_(users)))]
        by_client = ("bookings", "intake_responses", "sessions", "case_plans", "assessments", "assignments", "case_memory_chunks",
                     "journey_assignments")
        by_profile = ("availability_slots", "intake_forms", "therapist_licenses")
        for table in by_client:
            n = db.scalar(text(f"SELECT count(*) FROM {table} WHERE practice_id IS NULL AND client_id = ANY(:ids)"), {"ids": users})
            assert n == 0, f"{table} has {n} untagged seeded rows"
        for table in by_profile:
            n = db.scalar(text(f"SELECT count(*) FROM {table} WHERE practice_id IS NULL AND therapist_id = ANY(:ids)"), {"ids": profiles})
            assert n == 0, f"{table} has {n} untagged seeded rows"


def test_an_independent_therapist_has_untagged_rows_not_errors() -> None:
    email = f"indep-{uuid4().hex[:8]}@example.com"
    with SessionLocal() as db:
        user = User(email=email, password_hash="x", role="therapist")
        db.add(user)
        db.flush()
        profile = TherapistProfile(user_id=user.id, bio="", approaches=[], languages=[], specialisations=[], practice_id=None)
        db.add(profile)
        db.flush()
        start = datetime.now(timezone.utc) + timedelta(days=3)
        slot = AvailabilitySlot(therapist_id=profile.id, starts_at=start, ends_at=start + timedelta(hours=1))
        db.add(slot)
        db.commit()
        assert slot.practice_id is None
        db.execute(delete(User).where(User.id == user.id))
        db.commit()


def test_an_explicit_practice_id_is_kept(seeded) -> None:
    with SessionLocal() as db:
        other = db.scalar(select(Practice.id).where(Practice.slug != "calm-minds-bengaluru"))
        alpha = db.scalar(select(User.id).where(User.email == "client@example.com"))
        entry = MoodCheckin(client_id=alpha, entry_date=date(2031, 1, 1), mood=3, sleep_hours=7, practice_id=other)
        db.add(entry)
        db.commit()
        assert entry.practice_id == other


def test_migration_backfills_existing_rows_from_the_treating_therapist() -> None:
    cfg = Config("backend/alembic.ini")
    tag = uuid4().hex[:8]
    command.downgrade(cfg, "20261203_023")
    try:
        with owner_engine.begin() as conn:
            def one(sql, **p):
                return conn.execute(text(sql + " RETURNING id"), p).scalar()
            now = datetime.now(timezone.utc)
            owner = one("INSERT INTO users (email,password_hash,role,language,created_at,is_active,is_verified) VALUES (:e,'x','practice_owner','en',:n,true,true)", e=f"o-{tag}@example.com", n=now)
            practice = one("INSERT INTO practices (name,slug,owner_id,status,verified,page_json) VALUES ('P',:s,:o,'draft',false,'{}')", s=f"p-{tag}", o=owner)
            th = one("INSERT INTO users (email,password_hash,role,language,created_at,is_active,is_verified) VALUES (:e,'x','therapist','en',:n,true,true)", e=f"t-{tag}@example.com", n=now)
            profile = one("INSERT INTO therapist_profiles (user_id,practice_id,bio,approaches,languages,verified) VALUES (:u,:p,'','[]','[]',false)", u=th, p=practice)
            cl = one("INSERT INTO users (email,password_hash,role,language,created_at,is_active,is_verified) VALUES (:e,'x','client','en',:n,true,true)", e=f"c-{tag}@example.com", n=now)
            slot = one("INSERT INTO availability_slots (therapist_id,starts_at,ends_at) VALUES (:t,:a,:b)", t=profile, a=now, b=now + timedelta(hours=1))
            booking = one("INSERT INTO bookings (client_id,availability_slot_id,status,created_at,room_token) VALUES (:c,:s,'confirmed',:n,:r)", c=cl, s=slot, n=now, r=uuid4().hex)
            plan = one("INSERT INTO case_plans (client_id,therapist_user_id,version,approach,formulation_text,goals_json,created_at) VALUES (:c,:t,1,'CBT','f','[]',:n)", c=cl, t=th, n=now)
            mood = one("INSERT INTO mood_checkins (client_id,entry_date,mood,sleep_hours,created_at,updated_at) VALUES (:c,:d,3,7,:n,:n)", c=cl, d=date(2031, 2, 2), n=now)
            journal = one("INSERT INTO journal_entries (client_id,text,created_at) VALUES (:c,'hello',:n)", c=cl, n=now)
            assessment = one("INSERT INTO assessments (client_id,recorded_by,type,item_scores,total,taken_at) VALUES (:c,:t,'PHQ9','[0,0,0,0,0,0,0,0,0]',0,:n)", c=cl, t=th, n=now)
        command.upgrade(cfg, "head")
        with owner_engine.connect() as conn:
            def practice_of(table, row_id):
                return conn.execute(text(f"SELECT practice_id FROM {table} WHERE id = :i"), {"i": row_id}).scalar()
            for table, row_id in (("availability_slots", slot), ("bookings", booking), ("case_plans", plan), ("mood_checkins", mood),
                                  ("journal_entries", journal), ("assessments", assessment)):
                assert practice_of(table, row_id) == practice, table
    finally:
        command.upgrade(cfg, "head")
        with owner_engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE email LIKE :p"), {"p": f"%-{tag}@example.com"})
            conn.execute(text("DELETE FROM practices WHERE slug = :s"), {"s": f"p-{tag}"})
