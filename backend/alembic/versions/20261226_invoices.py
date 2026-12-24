"""session fees: practice billing details and invoices

Revision ID: 20261226_033
Revises: 20261225_032
Create Date: 2026-12-26 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20261226_033"
down_revision = "20261225_032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("practices", sa.Column("billing", sa.JSON(), nullable=False, server_default="{}"))
    op.add_column("practices", sa.Column("last_invoice", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "invoices", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True),
        *(sa.Column(c, sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True) for c in ("client_id", "therapist_user_id")),
        sa.Column("booking_id", sa.Integer(), sa.ForeignKey("bookings.id", ondelete="SET NULL"), nullable=True),
        sa.Column("number", sa.String(24), nullable=False), sa.Column("description", sa.Text(), nullable=False),
        *(sa.Column(c, sa.Integer(), nullable=False) for c in ("subtotal", "tax", "total")),
        sa.Column("tax_percent", sa.Numeric(4, 2), nullable=False, server_default="0"), sa.Column("issuer", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False), sa.Column("method", sa.String(16), nullable=True), sa.Column("reference", sa.String(40), nullable=True),
        sa.Column("due_on", sa.Date(), nullable=True), sa.Column("client_key", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        *(sa.Column(c, sa.DateTime(timezone=True), nullable=True) for c in ("reported_at", "paid_at", "voided_at")),
        sa.UniqueConstraint("practice_id", "number", name="uq_invoice_number"),
        sa.UniqueConstraint("therapist_user_id", "client_key", name="uq_invoice_once"),
        sa.CheckConstraint("subtotal > 0 AND tax >= 0 AND total = subtotal + tax", name="ck_invoice_amounts"))
    op.create_index("uq_invoice_live_booking", "invoices", ["booking_id"], unique=True, postgresql_where=sa.text("status <> 'void'"))
    add_policy("invoices", mine="therapist_user_id = app_user_id()", client_read="client_id = app_user_id()")


def downgrade() -> None:
    op.drop_table("invoices")
    op.drop_column("practices", "last_invoice")
    op.drop_column("practices", "billing")
