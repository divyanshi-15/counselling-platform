"""daily LLM token usage per practice, agent and model

Revision ID: 20261201_021
Revises: 20261124_020
Create Date: 2026-12-01 09:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "20261201_021"
down_revision = "20261124_020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "llm_usage",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("practice_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("agent", sa.String(32), nullable=False),
        sa.Column("model", sa.String(64), nullable=False),
        sa.Column("calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_in", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=True),
        sa.UniqueConstraint("day", "practice_id", "agent", "model", name="uq_llm_usage_day_practice_agent_model"),
    )
    op.create_index("ix_llm_usage_id", "llm_usage", ["id"])
    op.create_index("ix_llm_usage_day", "llm_usage", ["day"])


def downgrade() -> None:
    op.drop_table("llm_usage")
