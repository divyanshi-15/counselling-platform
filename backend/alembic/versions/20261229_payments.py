"""online payments, refunds, session packages, late-cancellation fees

Revision ID: 20261229_036
Revises: 20261228_035
Create Date: 2026-12-29 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20261229_036"
down_revision = "20261228_035"
branch_labels = None
depends_on = None


def _start(*people: str) -> list[sa.Column]:
    return [sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True),
            *(sa.Column(c, sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True) for c in people)]


def _created() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False)


def upgrade() -> None:
    both = ("client_id", "therapist_user_id")
    op.add_column("practices", sa.Column("gateway", sa.JSON(), nullable=True))
    op.add_column("invoices", sa.Column("refunded", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "online_payments", *_start(*both), sa.Column("invoice_id", sa.Integer(), sa.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("amount", sa.Integer(), nullable=False), sa.Column("provider_ref", sa.String(64), nullable=False, unique=True),
        sa.Column("url", sa.String(300), nullable=False), sa.Column("status", sa.String(16), nullable=False), sa.Column("payment_ref", sa.String(64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False), _created())
    op.create_table(
        "refunds", *_start(*both), sa.Column("invoice_id", sa.Integer(), sa.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("amount", sa.Integer(), nullable=False), sa.Column("method", sa.String(16), nullable=False), sa.Column("reference", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False), sa.Column("client_key", sa.String(64), nullable=False), _created(),
        sa.UniqueConstraint("invoice_id", "client_key", name="uq_refund_once"), sa.CheckConstraint("amount > 0", name="ck_refund_amount"))
    op.create_table(
        "session_packages", *_start("therapist_user_id"), sa.Column("title", sa.String(100), nullable=False),
        *(sa.Column(c, sa.Integer(), nullable=False) for c in ("sessions", "price", "valid_days")), sa.Column("active", sa.Boolean(), nullable=False), _created())
    op.create_table(
        "client_packages", *_start(*both), sa.Column("invoice_id", sa.Integer(), sa.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("title", sa.String(100), nullable=False), sa.Column("sessions", sa.Integer(), nullable=False), sa.Column("used", sa.Integer(), nullable=False),
        sa.Column("expires_on", sa.Date(), nullable=False), _created(), sa.CheckConstraint("used >= 0 AND used <= sessions", name="ck_client_package_used"))
    op.add_column("bookings", sa.Column("client_package_id", sa.Integer(), sa.ForeignKey("client_packages.id", ondelete="SET NULL", name="fk_bookings_client_package"), nullable=True))
    for table in ("online_payments", "refunds", "client_packages"):
        add_policy(table, mine="therapist_user_id = app_user_id()", client_read="client_id = app_user_id()")
    add_policy("session_packages", mine="therapist_user_id = app_user_id()", public=True)


def downgrade() -> None:
    op.drop_column("bookings", "client_package_id")
    for table in ("client_packages", "session_packages", "refunds", "online_payments"):
        op.drop_table(table)
    op.drop_column("invoices", "refunded")
    op.drop_column("practices", "gateway")
