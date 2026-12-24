"""video calls, consent records and the note-taker

Revision ID: 20261225_031
Revises: 20261224_030
Create Date: 2026-12-25 09:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20261225_031"
down_revision = "20261224_030"
branch_labels = None
depends_on = None


def _ts(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _user(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)


def upgrade() -> None:
    op.create_table(
        "consent_records",
        sa.Column("id", sa.Integer(), primary_key=True), _user("user_id"),
        sa.Column("kind", sa.String(32), nullable=False), sa.Column("version", sa.String(16), nullable=False),
        sa.Column("granted", sa.Boolean(), nullable=False), _ts("created_at", False))
    for table, columns in {
        "call_sessions": [_ts("client_joined_at"), _ts("therapist_joined_at"), _ts("started_at"), _ts("ended_at")],
        "session_recordings": [
            sa.Column("status", sa.String(16), nullable=False), _ts("requested_at", False), _ts("consented_at"), _ts("updated_at", False),
            sa.Column("consent_version", sa.String(16), nullable=True),
            sa.Column("parts", sa.Integer(), nullable=False, server_default="0"), sa.Column("bytes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("transcript", sa.JSON(), nullable=True), sa.Column("draft_json", sa.JSON(), nullable=True),
            sa.Column("draft_note", sa.String(200), nullable=True), sa.Column("risk_flag", sa.Boolean(), nullable=False, server_default=sa.false())],
    }.items():
        op.create_table(
            table, sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True),
            sa.Column("booking_id", sa.Integer(), sa.ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False, unique=True),
            _user("client_id"), _user("therapist_user_id"), *columns)
        # clients act through the API, which shows them a status only; the rows hold the transcript
        add_policy(table, mine="therapist_user_id = app_user_id()")


def downgrade() -> None:
    for table in ("session_recordings", "call_sessions", "consent_records"):
        op.drop_table(table)
