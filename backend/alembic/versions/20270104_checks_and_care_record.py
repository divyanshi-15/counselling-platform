"""what a client wants from a session and how it went; and a care record they can take with them

Revision ID: 20270104_042
Revises: 20270103_041
"""
import sqlalchemy as sa
from alembic import op

from backend.alembic.policies import add_policy

revision = "20270104_042"
down_revision = "20270103_041"
branch_labels = None
depends_on = None


def _fk(name: str, to: str, *, on: str = "CASCADE", nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey(f"{to}.id", ondelete=on), nullable=nullable, index=True)


def _when(name: str, *, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "session_checks", sa.Column("id", sa.Integer(), primary_key=True), _fk("practice_id", "practices", on="SET NULL", nullable=True), _fk("client_id", "users"),
        _fk("therapist_user_id", "users"), sa.Column("booking_id", sa.Integer(), sa.ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("agenda", sa.Text(), nullable=True), sa.Column("ratings", sa.JSON(), nullable=True), sa.Column("comment", sa.Text(), nullable=True), _when("rated_at"))
    op.create_table(
        "care_shares", sa.Column("id", sa.Integer(), primary_key=True), _fk("practice_id", "practices", on="SET NULL", nullable=True), _fk("client_id", "users"),
        sa.Column("label", sa.Text(), nullable=False), sa.Column("record", sa.JSON(), nullable=False), sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("pin_hash", sa.String(255), nullable=False), sa.Column("wrong_pins", sa.Integer(), nullable=False), sa.Column("opened", sa.Integer(), nullable=False),
        _when("last_opened_at"), _when("expires_at", nullable=False), _when("created_at", nullable=False))
    own = "client_id = app_user_id()"
    add_policy("session_checks", mine="therapist_user_id = app_user_id()", client_read=own, client_write=own)
    add_policy("care_shares", mine="false", client_read=own, client_write=own)


def downgrade() -> None:
    op.drop_table("care_shares")
    op.drop_table("session_checks")
