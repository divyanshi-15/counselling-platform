"""encrypt clinical text; hashed search tokens for case notes

Revision ID: 20261224_029
Revises: 20261224_028
Create Date: 2026-12-24 15:00:00.000000

Encrypts existing rows in place with the first key in CLINICAL_KEYS. Take a backup first.
"""

import sqlalchemy as sa
from alembic import op

from backend.app import crypto

revision = "20261224_029"
down_revision = "20261224_028"
branch_labels = None
depends_on = None

COLUMNS = [  # table, column, kind, keys left readable for queries
    ("sessions", "raw_notes", "text", ()), ("sessions", "structured_json", "json", ()),
    ("case_plans", "formulation_text", "text", ()), ("case_plans", "goals_json", "json", ()), ("case_plans", "update_notes", "text", ()),
    ("assessments", "item_scores", "json", ()), ("alerts", "payload", "json", ()), ("copilot_briefings", "briefing_json", "json", ()),
    ("checkins", "responses_json", "json", ()), ("mood_checkins", "note", "text", ()), ("journal_entries", "text", "text", ()),
    ("intake_responses", "answers_json", "json", ()), ("pending_actions", "payload", "json", ("client_id",)),
    ("case_memory_chunks", "text", "text", ()), ("agent_runs", "summary", "text", ()), ("agent_runs", "input_short", "text", ()),
    ("contact_messages", "message", "text", ()),
]
WIDEN = [("mood_checkins", "note", 500), ("journal_entries", "text", 2000), ("agent_runs", "input_short", 200)]


def upgrade() -> None:
    crypto.assert_keys_configured()
    conn = op.get_bind()
    for table, column, _ in WIDEN:
        op.alter_column(table, column, type_=sa.Text())
    op.drop_index("ix_case_memory_tsv", table_name="case_memory_chunks")
    op.drop_column("case_memory_chunks", "tsv")
    op.add_column("case_memory_chunks", sa.Column("tsv", sa.dialects.postgresql.TSVECTOR(), nullable=False, server_default=""))
    crypto.reindex_case_memory(conn)
    for table, column, kind, clear in COLUMNS:
        crypto.rewrite(conn, table, column, kind, clear)
    op.create_index("ix_case_memory_tsv", "case_memory_chunks", ["tsv"], postgresql_using="gin")


def downgrade() -> None:
    conn = op.get_bind()
    for table, column, kind, clear in COLUMNS:
        crypto.rewrite(conn, table, column, kind, clear, to_plain=True)
    op.drop_index("ix_case_memory_tsv", table_name="case_memory_chunks")
    op.drop_column("case_memory_chunks", "tsv")
    op.execute("ALTER TABLE case_memory_chunks ADD COLUMN tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED")
    op.create_index("ix_case_memory_tsv", "case_memory_chunks", ["tsv"], postgresql_using="gin")
    for table, column, size in WIDEN:
        op.alter_column(table, column, type_=sa.String(size))
