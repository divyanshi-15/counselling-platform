"""company programmes: an employer pays a practice for its staff's sessions

Revision ID: 20270103_041
Revises: 20270102_040
"""
import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20270103_041"
down_revision = "20270102_040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "programmes", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("company", sa.String(120), nullable=False), sa.Column("code", sa.String(16), nullable=False, unique=True),
        sa.Column("sessions_each", sa.Integer(), nullable=False), sa.Column("people", sa.Integer(), nullable=False), sa.Column("price", sa.Integer(), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False), sa.Column("ends_on", sa.Date(), nullable=False), sa.Column("report_hash", sa.String(64), nullable=True, unique=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table(
        "programme_members", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("programme_id", sa.Integer(), sa.ForeignKey("programmes.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("used", sa.Integer(), nullable=False), sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("programme_id", "client_id", name="uq_programme_member"), sa.CheckConstraint("used >= 0", name="ck_programme_member_used"))
    op.add_column("bookings", sa.Column("programme_id", sa.Integer(), sa.ForeignKey("programmes.id", ondelete="SET NULL", name="fk_bookings_programme"), nullable=True))
    op.create_index("ix_bookings_programme_id", "bookings", ["programme_id"])
    add_policy("programmes", mine="false", owner=True)
    add_policy("programme_members", mine="false", client_read="client_id = app_user_id()")  # not the owner: they may never learn who joined


def downgrade() -> None:
    op.drop_column("bookings", "programme_id")
    op.drop_table("programme_members")
    op.drop_table("programmes")
