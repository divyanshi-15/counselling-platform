"""invitations for a therapist's existing clients, with sessions they already paid for

Revision ID: 20270102_040
Revises: 20270101_039
"""
import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20270102_040"
down_revision = "20270101_039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "client_invites", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("therapist_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("accepted_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("email", sa.String(255), nullable=False), sa.Column("name", sa.Text(), nullable=False), sa.Column("sessions_paid", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True), sa.Column("status", sa.String(16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("therapist_user_id", "email", name="uq_client_invite_once"))
    add_policy("client_invites", mine="therapist_user_id = app_user_id()")
    op.alter_column("client_packages", "invoice_id", existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM client_packages WHERE invoice_id IS NULL")
    op.alter_column("client_packages", "invoice_id", existing_type=sa.Integer(), nullable=False)
    op.drop_table("client_invites")
