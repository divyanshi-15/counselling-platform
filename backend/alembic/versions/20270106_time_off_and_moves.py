"""time off is remembered; refunds say how many package sessions they take back; a therapist who changes practice keeps
reading and writing their own clients' records

Revision ID: 20270106_044
Revises: 20270105_043
"""
import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20270106_044"
down_revision = "20270105_043"
branch_labels = None
depends_on = None

TREATING = ("(client_id IN (SELECT b.client_id FROM bookings b JOIN availability_slots s ON s.id = b.availability_slot_id JOIN therapist_profiles tp ON tp.id = s.therapist_id "
            "WHERE tp.user_id = app_user_id() AND b.status <> 'cancelled') OR client_id IN (SELECT cp.client_id FROM case_plans cp WHERE cp.therapist_user_id = app_user_id()))")
CLIENT_WRITTEN = ("mood_checkins", "journal_entries", "assessments")


def _first_policies():
    path = Path(__file__).with_name("20261208_row_level_security.py")
    spec = importlib.util.spec_from_file_location("first_policies", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upgrade() -> None:
    first = _first_policies()
    for table, spec in first.SPEC.items():
        if spec.get("mine"):  # rows written at an earlier practice can still be changed by the person who wrote them; new rows cannot be put there
            op.execute(f"CREATE POLICY own_history ON {table} AS PERMISSIVE FOR UPDATE TO {first.ROLE} USING (app_role() = 'therapist' AND ({spec['mine']})) "
                       f"WITH CHECK (app_role() = 'therapist' AND ({spec['mine']}))")
    for table in CLIENT_WRITTEN:
        op.execute(f"CREATE POLICY treating_therapist ON {table} AS PERMISSIVE FOR SELECT TO {first.ROLE} USING (app_role() = 'therapist' AND {TREATING})")

    op.create_table(
        "therapist_time_off", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("therapist_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("first_day", sa.Date(), nullable=False), sa.Column("last_day", sa.Date(), nullable=False), sa.CheckConstraint("last_day >= first_day", name="ck_time_off_order"))
    add_policy("therapist_time_off", mine="therapist_user_id = app_user_id()")
    op.add_column("refunds", sa.Column("sessions", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("refunds", "sessions")
    op.drop_table("therapist_time_off")
    for table in CLIENT_WRITTEN:
        op.execute(f"DROP POLICY treating_therapist ON {table}")
    for table, spec in _first_policies().SPEC.items():
        if spec.get("mine"):
            op.execute(f"DROP POLICY own_history ON {table}")
