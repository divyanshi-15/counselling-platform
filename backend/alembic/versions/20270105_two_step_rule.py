"""a practice can require two-step login from everyone who works there

Revision ID: 20270105_043
Revises: 20270104_042
"""
import sqlalchemy as sa
from alembic import op

revision = "20270105_043"
down_revision = "20270104_042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("practices", sa.Column("two_step_required", sa.Boolean(), nullable=False, server_default="false"))


def downgrade() -> None:
    op.drop_column("practices", "two_step_required")
