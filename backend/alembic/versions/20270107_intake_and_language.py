"""answers keep the questions as they were asked; a questionnaire result remembers its language

Revision ID: 20270107_045
Revises: 20270106_044
"""
import sqlalchemy as sa
from alembic import op

revision = "20270107_045"
down_revision = "20270106_044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("intake_responses", sa.Column("questions_json", sa.JSON(), nullable=True))
    op.add_column("assessments", sa.Column("language", sa.String(5), nullable=False, server_default="en"))


def downgrade() -> None:
    op.drop_column("assessments", "language")
    op.drop_column("intake_responses", "questions_json")
