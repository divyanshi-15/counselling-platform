# 0004. Row-level security as the second lock

Status: accepted

## Context
ADR 0003 tags tenant rows with a `practice_id`. Application checks still decide who may read them, so one forgotten filter or a wrong join could expose another practice's clinical data. We want the database to refuse the read even when the code is wrong.

## Decision
- The app connects as **`app_user`**: not a superuser, no `BYPASSRLS`, and not the owner of any table. Migrations and `make` tasks that change schema run as the owner and are not subject to policies. The migration creates the role; production must set `APP_DB_PASSWORD`.
- Every transaction declares who is asking with `set_config(..., true)` (transaction-local): `app.role`, `app.user_id`, `app.practice_ids`. A request session starts as `anon` and becomes the signed-in user in the auth dependency; sessions opened by server code (jobs, scripts, handlers) are `system`. With nothing declared every policy is false, so a raw connection sees nothing private.
- One `tenant_access` policy per tenant table (21), built from a small spec in the migration:
  - a **therapist** reads rows of their practice, rows they authored (so history survives a move between practices), and may write only their own practice's rows or untagged rows of their own;
  - a **practice owner** reaches only their practice's non-clinical rows (bookings, availability, credentials), never sessions, plans, assessments, alerts, briefings, assignments, check-ins, case memory, journals, mood, intake responses or journeys;
  - an **admin** reaches only verification material;
  - a **client** reaches their own rows (and only the tables they use), never therapist-only tables;
  - **anyone** reads listing data (availability, education, licences, intake forms) of a published, verified practice.
- Therapist-to-client access (a booking or case plan with that therapist) stays an application rule; policies add the practice boundary underneath it.
- A few server steps must act past a user's own view: a client's crisis text raises an alert only their therapist may read, and finding a client's therapist reads case plans a client cannot. These use `system_privileges(db)` for those statements only.

## How it is proven
- `tests/test_rls.py`, run as `app_user`: the role cannot bypass policies; every tenant table has RLS and a policy; with no identity there are no rows; for every table another practice sees none of a practice's rows even with no filter in the query; owners and admins reach no clinical table; clients see only their own rows; another practice cannot write into this one; an unfiltered `UPDATE` or `DELETE` touches only own rows.
- The **whole** test suite also runs connected as `app_user` (`make test-rls`, and a second pytest step in CI), so every endpoint is exercised under the policies.

## Consequences
- Another practice's row is now invisible, so some cross-tenant requests return **404** instead of 403. Both are denials; the existence of the row is no longer revealed.
- An extra round trip per transaction to set the context.
- The API container still receives the whole `.env`, including the owner password. The role split protects against forgotten filters, not against code execution inside the container; splitting secrets across env files is a follow-up.
- A new tenant table needs a policy (a test fails without one), and new clinical code that reads past a user's view must say so with `system_privileges`.
