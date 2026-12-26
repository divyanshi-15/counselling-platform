"""invoices a practice sends to a company for its programme

Revision ID: 20270110_048
Revises: 20270109_047
"""
import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20270110_048"
down_revision = "20270109_047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "programme_invoices", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("programme_id", sa.Integer(), sa.ForeignKey("programmes.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("number", sa.String(32), nullable=False), sa.Column("first_month", sa.String(7), nullable=False), sa.Column("last_month", sa.String(7), nullable=False),
        sa.Column("sessions", sa.Integer(), nullable=False), sa.Column("price", sa.Integer(), nullable=False), sa.Column("subtotal", sa.BigInteger(), nullable=False),
        sa.Column("tax_percent", sa.Numeric(5, 2), nullable=False), sa.Column("tax", sa.BigInteger(), nullable=False), sa.Column("total", sa.BigInteger(), nullable=False),
        sa.Column("issuer", sa.JSON(), nullable=False), sa.Column("bill_to", sa.JSON(), nullable=False), sa.Column("status", sa.String(16), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False), sa.Column("token", sa.Text(), nullable=False), sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("method", sa.String(16), nullable=True), sa.Column("reference", sa.String(40), nullable=True), sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("practice_id", "number", name="uq_programme_invoice_number"),
        sa.CheckConstraint("subtotal > 0 AND tax >= 0 AND total = subtotal + tax", name="ck_programme_invoice_amounts"))
    op.create_index("uq_programme_invoice_live", "programme_invoices", ["programme_id", "first_month"], unique=True, postgresql_where=sa.text("status <> 'void'"))
    add_policy("programme_invoices", mine="false", owner=True)


def downgrade() -> None:
    op.drop_table("programme_invoices")
