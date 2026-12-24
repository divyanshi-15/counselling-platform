from __future__ import annotations

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from backend.app import models  # noqa: F401
from backend.app.db import Base, engine


def test_migrated_schema_matches_models_metadata() -> None:
    with engine.connect() as connection:
        migration_context = MigrationContext.configure(connection)
        differences = compare_metadata(migration_context, Base.metadata)

    assert differences == [], f"Database schema differs from models metadata: {differences}"


def test_therapist_booking_migration_has_unique_constraints_and_foreign_keys() -> None:
    with engine.connect() as connection:
        inspector = inspect(connection)
        availability_unique = {
            tuple(constraint["column_names"])
            for constraint in inspector.get_unique_constraints("availability_slots")
        }
        booking_unique = {
            tuple(constraint["column_names"])
            for constraint in inspector.get_unique_constraints("bookings")
        }
        availability_fks = inspector.get_foreign_keys("availability_slots")
        booking_indexes = inspector.get_indexes("bookings")
        booking_fks = inspector.get_foreign_keys("bookings")
        therapist_fks = inspector.get_foreign_keys("therapist_profiles")
        form_fks = inspector.get_foreign_keys("intake_forms")
        response_fks = inspector.get_foreign_keys("intake_responses")

    assert ("therapist_id", "starts_at", "ends_at") in availability_unique
    assert ("availability_slot_id",) not in booking_unique  # a slot can be booked again once a booking is cancelled...
    live = next(i for i in booking_indexes if i["name"] == "uq_bookings_live_slot")  # ...but holds one live booking at a time
    assert live["unique"] and live["column_names"] == ["availability_slot_id"] and "cancelled" in live["dialect_options"]["postgresql_where"]
    assert any(fk["constrained_columns"] == ["user_id"] and fk["referred_table"] == "users"
               for fk in therapist_fks)
    assert any(fk["constrained_columns"] == ["practice_id"] and fk["referred_table"] == "practices"
               for fk in therapist_fks)
    assert any(fk["constrained_columns"] == ["therapist_id"] and fk["referred_table"] == "therapist_profiles"
               for fk in availability_fks)
    assert any(fk["constrained_columns"] == ["client_id"] and fk["referred_table"] == "users"
               for fk in booking_fks)
    assert any(fk["constrained_columns"] == ["availability_slot_id"] and fk["referred_table"] == "availability_slots"
               for fk in booking_fks)
    assert any(fk["constrained_columns"] == ["therapist_id"] and fk["referred_table"] == "therapist_profiles"
               for fk in form_fks)
    assert any(fk["constrained_columns"] == ["booking_id"] and fk["referred_table"] == "bookings"
               for fk in response_fks)
    assert any(fk["constrained_columns"] == ["client_id"] and fk["referred_table"] == "users"
               for fk in response_fks)


def test_skill_building_tables_exist_with_unique_keys() -> None:
    with engine.connect() as connection:
        inspector = inspect(connection)
        assert {"mood_checkins", "journal_entries", "journeys", "journey_steps", "journey_assignments",
                "journey_step_progress", "reminder_preferences", "reminder_log"} <= set(inspector.get_table_names())
        mood_unique = {tuple(c["column_names"]) for c in inspector.get_unique_constraints("mood_checkins")}
        assert ("client_id", "entry_date") in mood_unique
