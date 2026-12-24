"""resource library, reviews, files in messages

Revision ID: 20261231_038
Revises: 20261230_037
Create Date: 2026-12-31 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20261231_038"
down_revision = "20261230_037"
branch_labels = None
depends_on = None


def _start(*people: str) -> list[sa.Column]:
    return [sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="SET NULL"), nullable=True, index=True),
            *(sa.Column(c, sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True) for c in people)]


def _created() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False)


def upgrade() -> None:
    both = ("client_id", "therapist_user_id")
    op.create_table(
        "resources", *_start("therapist_user_id"), sa.Column("title", sa.String(120), nullable=False), sa.Column("summary", sa.String(300), nullable=False),
        sa.Column("body", sa.Text(), nullable=True), sa.Column("url", sa.String(500), nullable=True), sa.Column("language", sa.String(5), nullable=False),
        sa.Column("topic", sa.String(30), nullable=False), sa.Column("public", sa.Boolean(), nullable=False), _created())
    op.create_table(
        "resource_shares", *_start(*both), sa.Column("resource_id", sa.Integer(), sa.ForeignKey("resources.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True), _created(), sa.UniqueConstraint("resource_id", *both, name="uq_resource_share"))
    op.create_table(
        "reviews", *_start(*both), sa.Column("stars", sa.Integer(), nullable=False), sa.Column("text", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, index=True), _created(), sa.UniqueConstraint(*both, name="uq_review_once"),
        sa.CheckConstraint("stars BETWEEN 1 AND 5", name="ck_review_stars"))
    op.create_table(
        "message_files", *_start(*both), sa.Column("message_id", sa.Integer(), sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("sender", sa.String(16), nullable=False), sa.Column("filename", sa.Text(), nullable=False), sa.Column("content_type", sa.String(50), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False), sa.Column("storage_key", sa.String(64), nullable=False, unique=True), _created())
    mine, theirs = "therapist_user_id = app_user_id()", "client_id = app_user_id()"
    # the library: also a colleague's public pieces and, for a client, what was shared with them
    add_policy("resources", mine=mine, client_read="EXISTS (SELECT 1 FROM resource_shares s WHERE s.resource_id = resources.id AND s.client_id = app_user_id())")
    op.execute("""CREATE POLICY public_library ON resources AS PERMISSIVE FOR SELECT TO app_user USING (
        resources.public AND EXISTS (SELECT 1 FROM practices p WHERE p.id = resources.practice_id AND p.verified AND p.status = 'published'))""")
    add_policy("resource_shares", mine=mine, client_read=theirs)
    add_policy("reviews", mine=mine, client_read=theirs, client_write=theirs)
    add_policy("message_files", mine=mine, client_read=theirs, client_write=f"{theirs} AND sender = 'client'")


def downgrade() -> None:
    op.execute("DROP POLICY tenant_access ON resources")  # it reads resource_shares
    for table in ("message_files", "reviews", "resource_shares", "resources"):
        op.drop_table(table)
