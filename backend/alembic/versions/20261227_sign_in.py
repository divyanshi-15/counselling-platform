"""sign-in: confirmed email, two-step login, Google identities

Revision ID: 20261227_034
Revises: 20261226_033
Create Date: 2026-12-27 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "20261227_034"
down_revision = "20261226_033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("has_password", sa.Boolean(), nullable=False, server_default="true"))
    op.add_column("password_reset_tokens", sa.Column("purpose", sa.String(16), nullable=False, server_default="reset"))
    op.create_table(
        "user_mfa", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("secret", sa.Text(), nullable=False), sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_step", sa.BigInteger(), nullable=False), sa.Column("recovery_hashes", sa.JSON(), nullable=False))
    op.create_table(
        "user_identities", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("provider", sa.String(16), nullable=False), sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("provider", "subject", name="uq_identity_subject"), sa.UniqueConstraint("user_id", "provider", name="uq_identity_user"))


def downgrade() -> None:
    op.drop_table("user_identities")
    op.drop_table("user_mfa")
    op.drop_column("password_reset_tokens", "purpose")
    op.drop_column("users", "has_password")
    op.drop_column("users", "email_verified_at")
