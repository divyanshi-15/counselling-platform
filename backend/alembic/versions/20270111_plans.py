"""what a practice pays Saarthi

Revision ID: 20270111_049
Revises: 20270110_048
"""
import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20270111_049"
down_revision = "20270110_048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "practice_plans", sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("plan", sa.String(16), nullable=False), sa.Column("trial_until", sa.Date(), nullable=False), sa.Column("paid_until", sa.Date(), nullable=True))
    op.create_table(
        "plan_payments", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("plan", sa.String(16), nullable=False), sa.Column("months", sa.Integer(), nullable=False), sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("reference", sa.String(40), nullable=False), sa.Column("status", sa.String(16), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True), sa.Column("covers_until", sa.Date(), nullable=True),
        sa.CheckConstraint("amount > 0 AND months > 0", name="ck_plan_payment_amount"))
    op.create_index("uq_plan_payment_waiting", "plan_payments", ["practice_id"], unique=True, postgresql_where=sa.text("status = 'waiting'"))
    op.create_index("uq_plan_payment_reference", "plan_payments", ["reference"], unique=True, postgresql_where=sa.text("status <> 'declined'"))
    add_policy("practice_plans", mine="false", owner=True)
    add_policy("plan_payments", mine="false", owner=True)


def downgrade() -> None:
    op.drop_table("plan_payments")
    op.drop_table("practice_plans")
