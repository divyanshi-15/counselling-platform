"""cancel and reschedule bookings

Revision ID: 20261224_027
Revises: 20261224_026
Create Date: 2026-12-24 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "20261224_027"
down_revision = "20261224_026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("availability_slots", sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("bookings", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("bookings", sa.Column("cancelled_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True))
    # A slot could be booked only once, ever. Now: one live booking at a time.
    op.execute("""
        DO $$ DECLARE c text; BEGIN
          FOR c IN SELECT conname FROM pg_constraint WHERE conrelid = 'bookings'::regclass AND contype = 'u'
                   AND conkey = ARRAY[(SELECT attnum FROM pg_attribute WHERE attrelid = 'bookings'::regclass AND attname = 'availability_slot_id')]
          LOOP EXECUTE format('ALTER TABLE bookings DROP CONSTRAINT %I', c); END LOOP;
        END $$;""")
    op.execute("DROP INDEX IF EXISTS ix_bookings_availability_slot_id")
    op.create_index("ix_bookings_availability_slot_id", "bookings", ["availability_slot_id"])
    op.create_index("uq_bookings_live_slot", "bookings", ["availability_slot_id"], unique=True, postgresql_where=sa.text("status <> 'cancelled'"))


def downgrade() -> None:
    # The old rule allows one booking per slot, so cancelled ones that share a slot cannot stay.
    op.execute("DELETE FROM bookings WHERE status = 'cancelled'")
    op.drop_index("uq_bookings_live_slot", table_name="bookings")
    op.drop_index("ix_bookings_availability_slot_id", table_name="bookings")
    op.create_unique_constraint("bookings_availability_slot_id_key", "bookings", ["availability_slot_id"])
    op.drop_column("bookings", "cancelled_by")
    op.drop_column("bookings", "cancelled_at")
    op.drop_column("availability_slots", "withdrawn_at")
