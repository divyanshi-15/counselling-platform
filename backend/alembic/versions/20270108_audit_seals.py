"""the audit log can be added to but not changed, and every entry is sealed into a chain

Revision ID: 20270108_046
Revises: 20270107_045
"""
import sqlalchemy as sa
from alembic import op

revision = "20270108_046"
down_revision = "20270107_045"
branch_labels = None
depends_on = None
TABLES = ("audit_log", "audit_seals")


def upgrade() -> None:
    op.create_table(
        "audit_seals", sa.Column("number", sa.Integer(), primary_key=True, autoincrement=False), sa.Column("audit_id", sa.Integer(), nullable=False, unique=True),
        sa.Column("key_id", sa.String(12), nullable=False), sa.Column("mac", sa.String(64), nullable=False), sa.Column("sealed_at", sa.DateTime(timezone=True), nullable=False))
    op.execute("CREATE FUNCTION audit_is_append_only() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'the audit log cannot be changed'; END $$")
    for table in TABLES:
        op.execute(f"CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION audit_is_append_only()")
        op.execute(f"CREATE TRIGGER no_truncate BEFORE TRUNCATE ON {table} FOR EACH STATEMENT EXECUTE FUNCTION audit_is_append_only()")
        op.execute(f"REVOKE UPDATE, DELETE ON {table} FROM app_user")


def downgrade() -> None:
    op.execute("DROP TRIGGER no_truncate ON audit_log")
    op.execute("DROP TRIGGER append_only ON audit_log")
    op.drop_table("audit_seals")
    op.execute("DROP FUNCTION audit_is_append_only()")
    op.execute("GRANT UPDATE, DELETE ON audit_log TO app_user")
