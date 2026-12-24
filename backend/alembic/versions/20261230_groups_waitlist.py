"""group sessions and waitlist

Revision ID: 20261230_037
Revises: 20261229_036
Create Date: 2026-12-30 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20261230_037"
down_revision = "20261229_036"
branch_labels = None
depends_on = None


def _fk(name: str, to: str, *, on: str = "CASCADE", nullable: bool = False, index: bool = True) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey(f"{to}.id", ondelete=on), nullable=nullable, index=index)


def _start() -> list[sa.Column]:
    return [sa.Column("id", sa.Integer(), primary_key=True), _fk("practice_id", "practices", on="SET NULL", nullable=True), _fk("therapist_user_id", "users")]


def _when(name: str, *, nullable: bool = False, index: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable, index=index)


def upgrade() -> None:
    op.create_table(
        "groups", *_start(), sa.Column("title", sa.String(100), nullable=False), sa.Column("description", sa.String(1000), nullable=False),
        sa.Column("language", sa.String(5), nullable=False), sa.Column("place", sa.String(200), nullable=True), sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("fee", sa.Integer(), nullable=False), sa.Column("open", sa.Boolean(), nullable=False), _when("created_at"))
    op.create_table("group_meetings", *_start(), _fk("group_id", "groups"), _when("starts_at", index=True), _when("ends_at"), _when("cancelled_at", nullable=True))
    op.create_table(
        "group_members", *_start(), _fk("group_id", "groups"), _fk("client_id", "users"), _fk("invoice_id", "invoices", on="SET NULL", nullable=True, index=False),
        sa.Column("shown_name", sa.Text(), nullable=False), sa.Column("status", sa.String(16), nullable=False), _when("joined_at"),
        sa.UniqueConstraint("group_id", "client_id", name="uq_group_member"))
    op.create_table(
        "waitlist_entries", *_start(), _fk("client_id", "users"), *(sa.Column(c, sa.JSON(), nullable=False) for c in ("days", "parts", "known_slots")),
        _when("emailed_at", nullable=True), _when("created_at"), sa.UniqueConstraint("client_id", "therapist_user_id", name="uq_waitlist_once"))
    mine = "therapist_user_id = app_user_id()"
    add_policy("groups", mine=mine, public=True)
    add_policy("group_meetings", mine=mine, public=True)
    add_policy("group_members", mine=mine, client_read="client_id = app_user_id()")
    add_policy("waitlist_entries", mine=mine, client_read="client_id = app_user_id()", client_write="client_id = app_user_id()")


def downgrade() -> None:
    for table in ("waitlist_entries", "group_members", "group_meetings", "groups"):
        op.drop_table(table)
