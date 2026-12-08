"""row-level security on the tenant tables, and the restricted app_user role

Revision ID: 20261208_025
Revises: 20261207_024
Create Date: 2026-12-08 09:00:00.000000

The app connects as `app_user` (no superuser, no BYPASSRLS, not the table owner), so these policies always apply to it.
Migrations, and anything run as the owner, bypass them. Each transaction sets app.role / app.user_id / app.practice_ids
(see backend/app/db.py); with nothing set, every policy is false and the tables are empty.
"""

import os
from typing import Any

from alembic import op

revision = "20261208_025"
down_revision = "20261207_024"
branch_labels = None
depends_on = None

ROLE = "app_user"

PUBLIC = "EXISTS (SELECT 1 FROM practices p WHERE p.id = {t}.practice_id AND p.verified AND p.status = 'published')"
MY_PROFILE = "{col} IN (SELECT id FROM therapist_profiles WHERE user_id = app_user_id())"

# table: dict(mine, owner, admin, public, client_read, client_write, parent)
#   mine         therapist's own rows even when untagged (an independent therapist)
#   owner        a practice owner may reach the practice's rows (never clinical tables)
#   admin        an admin may reach it (verification material only)
#   public       readable by anyone (a published, verified practice's listing data)
#   client_read / client_write   SQL predicate for the signed-in client's own rows
#   parent       "a visible parent row exists": therapists and clients reach child rows through their parent
#   library      shared rows (no author, no practice) any therapist may read, such as library journey templates
SPEC: dict[str, dict[str, Any]] = {
    "therapist_education": dict(mine=MY_PROFILE.format(col="therapist_id"), owner=True, admin=True, public=True),
    "therapist_licenses": dict(mine=MY_PROFILE.format(col="therapist_id"), owner=True, admin=True, public=True),
    "verification_documents": dict(mine="owner_type = 'therapist' AND owner_id IN (SELECT id FROM therapist_profiles WHERE user_id = app_user_id())",
                                   owner=True, admin=True),
    "availability_slots": dict(mine=MY_PROFILE.format(col="therapist_id"), owner=True, public=True),
    "intake_forms": dict(mine=MY_PROFILE.format(col="therapist_id"), public=True),
    "bookings": dict(mine="EXISTS (SELECT 1 FROM availability_slots s JOIN therapist_profiles tp ON tp.id = s.therapist_id "
                          "WHERE s.id = availability_slot_id AND tp.user_id = app_user_id())",
                     owner=True, client_read="client_id = app_user_id()", client_write="client_id = app_user_id()"),
    "intake_responses": dict(mine="EXISTS (SELECT 1 FROM bookings b WHERE b.id = booking_id)",
                             client_read="client_id = app_user_id()", client_write="client_id = app_user_id()"),
    "case_memory_chunks": dict(mine="therapist_user_id = app_user_id()"),
    "sessions": dict(mine="therapist_user_id = app_user_id()"),
    "case_plans": dict(mine="therapist_user_id = app_user_id()"),
    "assessments": dict(mine="recorded_by = app_user_id()", client_read="client_id = app_user_id()"),
    "alerts": dict(mine="therapist_user_id = app_user_id()", client_write="client_id = app_user_id()"),
    "copilot_briefings": dict(mine="therapist_user_id = app_user_id()"),
    "assignments": dict(mine="therapist_user_id = app_user_id()", client_read="client_id = app_user_id()",
                        client_write="client_id = app_user_id()"),
    "checkins": dict(parent="EXISTS (SELECT 1 FROM assignments a WHERE a.id = assignment_id)"),
    "mood_checkins": dict(client_read="client_id = app_user_id()", client_write="client_id = app_user_id()"),
    "journal_entries": dict(client_read="client_id = app_user_id()", client_write="client_id = app_user_id()"),
    "journeys": dict(mine="created_by = app_user_id()", library="created_by IS NULL",
                     client_read="EXISTS (SELECT 1 FROM journey_assignments ja WHERE ja.journey_id = journeys.id)"),
    "journey_steps": dict(parent="EXISTS (SELECT 1 FROM journeys j WHERE j.id = journey_id)"),
    "journey_assignments": dict(mine="therapist_user_id = app_user_id()", client_read="client_id = app_user_id()"),
    "journey_step_progress": dict(parent="EXISTS (SELECT 1 FROM journey_assignments ja WHERE ja.id = assignment_id)"),
}
TABLES = list(SPEC)


def _expr(table: str, spec: dict, *, write: bool) -> str:
    parts = ["app_role() = 'system'"]
    if spec.get("admin"):
        parts.append("app_role() = 'admin'")
    if spec.get("owner"):
        parts.append(f"(app_role() = 'practice_owner' AND {table}.practice_id = ANY (app_practice_ids()))")
    # A therapist always reads rows they authored (history survives a move between practices); they may only write rows
    # for their own practice, or untagged rows of their own.
    mine = ""
    if spec.get("mine"):
        mine = f" OR (practice_id IS NULL AND ({spec['mine']}))" if write else f" OR ({spec['mine']})"
    parent = f" OR ({spec['parent']})" if spec.get("parent") else ""
    if spec.get("library") and not write:
        parent += f" OR ({spec['library']})"
    parts.append(f"(app_role() = 'therapist' AND ({table}.practice_id = ANY (app_practice_ids()){mine}{parent}))")
    client = spec.get("client_write" if write else "client_read")
    if client:
        parts.append(f"(app_role() = 'client' AND ({client}))")
    if spec.get("parent"):
        parts.append(f"(app_role() = 'client' AND ({spec['parent']}))")
    if spec.get("public") and not write:
        parts.append("(" + PUBLIC.format(t=table) + ")")
    return "\n    OR ".join(parts)


def _password() -> str:
    password = os.getenv("APP_DB_PASSWORD")
    if not password:
        if os.getenv("APP_ENV") == "production":
            raise RuntimeError("APP_DB_PASSWORD must be set to create the app_user role in production")
        password = "app_user"  # development and tests only
    return password.replace("'", "''")


def upgrade() -> None:
    op.execute(f"""
        DO $$ BEGIN
          IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
            CREATE ROLE {ROLE} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD '{_password()}';
          END IF;
        END $$;""")
    if os.getenv("APP_DB_PASSWORD"):
        op.execute(f"ALTER ROLE {ROLE} PASSWORD '{_password()}'")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {ROLE}")
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {ROLE}")
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {ROLE}")

    op.execute("CREATE OR REPLACE FUNCTION app_role() RETURNS text LANGUAGE sql STABLE AS $$ SELECT current_setting('app.role', true) $$")
    op.execute("CREATE OR REPLACE FUNCTION app_user_id() RETURNS integer LANGUAGE sql STABLE AS "
               "$$ SELECT NULLIF(current_setting('app.user_id', true), '')::integer $$")
    op.execute("CREATE OR REPLACE FUNCTION app_practice_ids() RETURNS integer[] LANGUAGE sql STABLE AS "
               "$$ SELECT COALESCE(string_to_array(NULLIF(current_setting('app.practice_ids', true), ''), ',')::integer[], ARRAY[]::integer[]) $$")

    for table in TABLES:
        spec = SPEC[table]
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_access ON {table} AS PERMISSIVE FOR ALL TO {ROLE}\n"
                   f"  USING ({_expr(table, spec, write=False)})\n  WITH CHECK ({_expr(table, spec, write=True)})")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_access ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION IF EXISTS app_practice_ids()")
    op.execute("DROP FUNCTION IF EXISTS app_user_id()")
    op.execute("DROP FUNCTION IF EXISTS app_role()")
