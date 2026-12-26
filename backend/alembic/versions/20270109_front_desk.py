"""front desk accounts

Revision ID: 20270109_047
Revises: 20270108_046
"""
import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20270109_047"
down_revision = "20270108_046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "practice_staff", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True), sa.Column("email", sa.String(255), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=True, unique=True), sa.Column("status", sa.String(16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("uq_staff_user", "practice_staff", ["user_id"], unique=True)
    op.create_index("uq_staff_live_email", "practice_staff", ["practice_id", "email"], unique=True, postgresql_where=sa.text("status <> 'removed'"))
    add_policy("practice_staff", mine="false", owner=True)


def downgrade() -> None:
    op.drop_table("practice_staff")
