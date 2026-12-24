"""reminders by text message, WhatsApp and browser notification

Revision ID: 20261228_035
Revises: 20261227_034
Create Date: 2026-12-28 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "20261228_035"
down_revision = "20261227_034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "contact_preferences", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        *(sa.Column(c, sa.Boolean(), nullable=False) for c in ("session_email", "session_sms", "session_whatsapp")),
        sa.Column("phone", sa.Text(), nullable=True), sa.Column("phone_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("code_hash", sa.String(64), nullable=True), sa.Column("code_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "push_subscriptions", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("endpoint", sa.String(1000), nullable=False, unique=True), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))


def downgrade() -> None:
    op.drop_table("push_subscriptions")
    op.drop_table("contact_preferences")
