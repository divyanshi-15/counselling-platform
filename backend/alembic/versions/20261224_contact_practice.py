"""contact messages belong to the practice they were sent to

Revision ID: 20261224_026
Revises: 20261208_025
Create Date: 2026-12-24 09:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "20261224_026"
down_revision = "20261208_025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("contact_messages", sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="CASCADE"), nullable=True))
    op.create_index("ix_contact_messages_practice_id", "contact_messages", ["practice_id"])


def downgrade() -> None:
    op.drop_index("ix_contact_messages_practice_id", table_name="contact_messages")
    op.drop_column("contact_messages", "practice_id")
