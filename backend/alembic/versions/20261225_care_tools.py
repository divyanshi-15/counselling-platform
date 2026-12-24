"""screening requests, direct homework, messages and notifications

Revision ID: 20261225_032
Revises: 20261225_031
Create Date: 2026-12-25 12:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20261225_032"
down_revision = "20261225_031"
branch_labels = None
depends_on = None

MINE, CLIENT = "therapist_user_id = app_user_id()", "client_id = app_user_id()"


def _ts(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _people() -> list[sa.Column]:
    return [sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True),
            *(sa.Column(c, sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True) for c in ("client_id", "therapist_user_id"))]


def upgrade() -> None:
    op.create_table(
        "screening_requests", *_people(), sa.Column("type", sa.String(8), nullable=False), sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("assessment_id", sa.Integer(), sa.ForeignKey("assessments.id", ondelete="CASCADE"), nullable=True), _ts("created_at", False))
    op.create_index("uq_screening_open", "screening_requests", ["client_id", "therapist_user_id", "type"], unique=True,
                    postgresql_where=sa.text("assessment_id IS NULL"))
    add_policy("screening_requests", mine=MINE, client_read=CLIENT)

    # homework a therapist gives directly has no AI proposal behind it, and may be a task of their own instead of a library exercise
    op.alter_column("assignments", "pending_action_id", nullable=True)
    op.alter_column("assignments", "exercise_id", nullable=True)
    op.add_column("assignments", sa.Column("title", sa.Text(), nullable=True))
    op.add_column("assignments", sa.Column("instructions", sa.Text(), nullable=True))
    op.add_column("assignments", sa.Column("due_on", sa.Date(), nullable=True))
    op.create_check_constraint("ck_assignment_has_content", "assignments", "exercise_id IS NOT NULL OR title IS NOT NULL")
    op.add_column("checkins", sa.Column("feedback", sa.Text(), nullable=True))
    op.add_column("checkins", _ts("feedback_at"))

    op.create_table(
        "messages", *_people(), sa.Column("sender", sa.String(16), nullable=False), sa.Column("text", sa.Text(), nullable=False),
        sa.Column("flagged", sa.Boolean(), nullable=False, server_default=sa.false()), sa.Column("client_key", sa.String(64), nullable=False),
        _ts("created_at", False), _ts("read_at"), sa.UniqueConstraint("client_id", "therapist_user_id", "sender", "client_key", name="uq_message_once"))
    op.create_index("ix_messages_thread", "messages", ["client_id", "therapist_user_id", "id"])
    add_policy("messages", mine=MINE, client_read=CLIENT, client_write=CLIENT + " AND sender = 'client'")

    op.create_table(
        "notifications", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("kind", sa.String(32), nullable=False), sa.Column("link", sa.String(200), nullable=False), _ts("created_at", False), _ts("read_at"))


def downgrade() -> None:
    op.drop_table("notifications")
    op.drop_table("messages")
    op.drop_column("checkins", "feedback_at")
    op.drop_column("checkins", "feedback")
    op.execute("DELETE FROM assignments WHERE exercise_id IS NULL OR pending_action_id IS NULL")  # the older schema cannot hold them
    op.drop_constraint("ck_assignment_has_content", "assignments")
    for column in ("due_on", "instructions", "title"):
        op.drop_column("assignments", column)
    op.alter_column("assignments", "exercise_id", nullable=False)
    op.alter_column("assignments", "pending_action_id", nullable=False)
    op.drop_table("screening_requests")
