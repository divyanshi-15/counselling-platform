"""a therapist's own Google Calendar

Revision ID: 20270112_050
Revises: 20270111_049
"""
import sqlalchemy as sa
from alembic import op

revision = "20270112_050"
down_revision = "20270111_049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "calendar_links", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("refresh_token", sa.Text(), nullable=False), sa.Column("calendar_id", sa.String(255), nullable=True), sa.Column("pushed", sa.JSON(), nullable=False),
        sa.Column("tried_at", sa.DateTime(timezone=True), nullable=True), sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("broken", sa.Boolean(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table(
        "calendar_busy", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False), sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False))


def downgrade() -> None:
    op.drop_table("calendar_busy")
    op.drop_table("calendar_links")
