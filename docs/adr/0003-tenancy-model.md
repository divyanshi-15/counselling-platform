# 0003. Tenancy model: the practice is the tenant

Status: accepted (row-level security on top of this lands in M1-10)

## Context
Saarthi is moving from one practice to many. Only four tables carried `practice_id`; clinical tables key on `client_id` and `therapist_user_id`, and every access check lives in application code. A forgotten filter would leak across practices. Clients are global users and may book with several practices, so "the client belongs to a practice" is not true.

## Decision
- The **practice is the tenant**. 21 tables gain a nullable `practice_id` (foreign key to `practices`, `ON DELETE SET NULL`, indexed): the therapist's own records (education, licences, documents, availability, intake form), bookings and intake responses, and everything clinical (sessions, case plans, assessments, alerts, briefings, assignments, check-ins, case memory, journeys and their steps and assignments).
- A row is tagged with the **practice of the treating therapist** when it is inserted (an ORM `before_insert` default in `backend/app/tenancy.py`, so no insert site can forget). Rows a client writes themselves (mood, journal) carry the practice of the client's latest case plan, else latest booking.
- **Clients keep access to their own rows across practices** by client id; `practice_id` is what stops one practice reading another's. Therapist-to-client access stays an application rule (a booking or case plan with that therapist); row-level security will add the practice boundary underneath it.
- **Nullable on purpose.** An independent therapist, or a client with no therapist yet, produces untagged rows. Those are reachable only through the owning user, never through a practice.
- Existing rows were **backfilled** in the migration from the treating therapist's profile, parents before children.
- **Every table is classified** in `tenancy.py` as tenant-scoped, already scoped, or exempt with a reason (accounts, the shared knowledge base, exercises, reminder settings, platform tables). A test fails for an unclassified table, so a new table cannot ship without deciding who owns its rows.

## Options considered
- **`NOT NULL` practice_id:** rejected; it would forbid independent therapists and clients who have not booked yet.
- **A schema per practice, or a database per practice:** strong isolation but heavy operations, and cross-practice clients (one person, several practices) fit poorly.
- **Application filters only (status quo):** the failure mode this change exists to remove.

## Consequences
- 21 new columns and indexes; the migration rewrites those tables once.
- A therapist moving practices does not move their old rows: history stays with the practice that created it.
- Queries added later can rely on `practice_id` for isolation, and M1-10 turns that into database-enforced policy.
