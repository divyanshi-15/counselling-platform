"""practice_id on tenant-scoped tables, backfilled from the treating therapist's practice

Revision ID: 20261207_024
Revises: 20261203_023
Create Date: 2026-12-07 09:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "20261207_024"
down_revision = "20261203_023"
branch_labels = None
depends_on = None

TABLES = ['therapist_education', 'therapist_licenses', 'verification_documents', 'availability_slots', 'intake_forms', 'bookings', 'intake_responses', 'case_memory_chunks', 'sessions', 'case_plans', 'assessments', 'alerts', 'copilot_briefings', 'assignments', 'checkins', 'journeys', 'journey_steps', 'journey_assignments', 'journey_step_progress', 'mood_checkins', 'journal_entries']

BACKFILL = {
    'therapist_education': (
        'UPDATE therapist_education t SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE t.therapist_id = tp.id'
    ),
    'therapist_licenses': (
        'UPDATE therapist_licenses t SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE t.therapist_id = tp.id'
    ),
    'verification_documents': (
        "UPDATE verification_documents d SET practice_id = CASE WHEN d.owner_type = 'practice' THEN d.owner_id ELSE (SELECT tp.practice_id FROM therapist_profiles tp WHERE tp.id = d.owner_id) END"
    ),
    'availability_slots': (
        'UPDATE availability_slots t SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE t.therapist_id = tp.id'
    ),
    'intake_forms': (
        'UPDATE intake_forms t SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE t.therapist_id = tp.id'
    ),
    'bookings': (
        'UPDATE bookings b SET practice_id = s.practice_id FROM availability_slots s WHERE b.availability_slot_id = s.id'
    ),
    'intake_responses': (
        'UPDATE intake_responses r SET practice_id = b.practice_id FROM bookings b WHERE r.booking_id = b.id'
    ),
    'case_memory_chunks': (
        'UPDATE case_memory_chunks t SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE t.therapist_user_id = tp.user_id'
    ),
    'sessions': (
        'UPDATE sessions t SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE t.therapist_user_id = tp.user_id'
    ),
    'case_plans': (
        'UPDATE case_plans t SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE t.therapist_user_id = tp.user_id'
    ),
    'assessments': (
        'UPDATE assessments t SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE t.recorded_by = tp.user_id'
    ),
    'alerts': (
        'UPDATE alerts t SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE t.therapist_user_id = tp.user_id'
    ),
    'copilot_briefings': (
        'UPDATE copilot_briefings t SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE t.therapist_user_id = tp.user_id'
    ),
    'assignments': (
        'UPDATE assignments t SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE t.therapist_user_id = tp.user_id'
    ),
    'checkins': (
        'UPDATE checkins c SET practice_id = a.practice_id FROM assignments a WHERE c.assignment_id = a.id'
    ),
    'journeys': (
        'UPDATE journeys j SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE j.created_by = tp.user_id'
    ),
    'journey_steps': (
        'UPDATE journey_steps s SET practice_id = j.practice_id FROM journeys j WHERE s.journey_id = j.id'
    ),
    'journey_assignments': (
        'UPDATE journey_assignments t SET practice_id = tp.practice_id FROM therapist_profiles tp WHERE t.therapist_user_id = tp.user_id'
    ),
    'journey_step_progress': (
        'UPDATE journey_step_progress p SET practice_id = a.practice_id FROM journey_assignments a WHERE p.assignment_id = a.id'
    ),
    'mood_checkins': (
        'UPDATE mood_checkins m SET practice_id = COALESCE((SELECT cp.practice_id FROM case_plans cp WHERE cp.client_id = m.client_id AND cp.practice_id IS NOT NULL ORDER BY cp.id DESC LIMIT 1), (SELECT b.practice_id FROM bookings b WHERE b.client_id = m.client_id AND b.practice_id IS NOT NULL ORDER BY b.id DESC LIMIT 1))'
    ),
    'journal_entries': (
        'UPDATE journal_entries m SET practice_id = COALESCE((SELECT cp.practice_id FROM case_plans cp WHERE cp.client_id = m.client_id AND cp.practice_id IS NOT NULL ORDER BY cp.id DESC LIMIT 1), (SELECT b.practice_id FROM bookings b WHERE b.client_id = m.client_id AND b.practice_id IS NOT NULL ORDER BY b.id DESC LIMIT 1))'
    ),
}


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("practice_id", sa.Integer(), sa.ForeignKey("practices.id", ondelete="SET NULL"), nullable=True))
        op.create_index(f"ix_{table}_practice_id", table, ["practice_id"])
    for table in TABLES:  # parents first, so children can read the parent's practice_id
        op.execute(BACKFILL[table])


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_index(f"ix_{table}_practice_id", table_name=table)
        op.drop_column(table, "practice_id")
