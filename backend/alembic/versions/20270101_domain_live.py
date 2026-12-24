"""a practice's own web address goes live once DNS proves it is theirs

Revision ID: 20270101_039
Revises: 20261231_038
"""
import sqlalchemy as sa
from alembic import op

revision = "20270101_039"
down_revision = "20261231_038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("practices", sa.Column("domain_live_at", sa.DateTime(timezone=True), nullable=True))
    # Anyone may type any address; only one practice can prove it. So an unproved claim never blocks the real owner.
    op.drop_index("ix_practices_custom_domain", table_name="practices")
    op.create_index("ix_practices_custom_domain", "practices", ["custom_domain"])
    op.create_index("uq_practices_live_domain", "practices", ["custom_domain"], unique=True, postgresql_where=sa.text("domain_live_at IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("uq_practices_live_domain", table_name="practices")
    op.drop_index("ix_practices_custom_domain", table_name="practices")
    # the old rule allowed one row for each address: keep the live one, or else the oldest
    op.execute("UPDATE practices p SET custom_domain = NULL, domain_confirmed_at = NULL WHERE custom_domain IS NOT NULL AND p.id <> "
               "(SELECT q.id FROM practices q WHERE q.custom_domain = p.custom_domain ORDER BY (q.domain_live_at IS NULL), q.id LIMIT 1)")
    op.create_index("ix_practices_custom_domain", "practices", ["custom_domain"], unique=True)
    op.drop_column("practices", "domain_live_at")
