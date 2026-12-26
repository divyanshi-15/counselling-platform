ROLE: Senior full-stack engineer building a production-quality counselling practice platform + AI case copilot for investor presentation. Seed data is synthetic but realistic; no 'demo' wording in the UI. Footer shows a small "Sample data" note; crisis notice and "skill-building support, not a replacement for therapy" stay on every client page. No placeholder TODOs, no unrequested features.
BRAND: Saarthi (rename if the user says so).

WORKING RULES
- Be terse. Never restate the spec.
- Read only the files you need.
- Run focused tests first, then the full `make test` once at the end; show only the last 30 lines.
- End every task by listing anything in the spec you did NOT do.

GIT
- After each task, once its focused tests pass: `git add -A && git commit -m "<message>" && git push`.
- Conventional Commits, imperative, max 72 chars, one short body line if needed.
- NO Co-Authored-By, no "Generated with", no session links, no attribution trailers of any kind, in commits or PR text.
- Never commit .env or secrets. If the push fails, report the error and stop; do not force-push.

STACK (do not substitute)
- Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, Arq on Redis 7 for jobs and scheduled work (see docs/adr/0002)
- PostgreSQL 16 + pgvector (pgvector/pgvector:pg16) in Docker Compose, no published DB port
- Anthropic SDK; models from env: MODEL_FAST=claude-haiku-5-5 (dev default), MODEL_SMART=claude-sonnet-5-5 (final demo only)
- fastembed multilingual-e5-small; scikit-learn logistic regression for risk triage
- Frontend: React + TS + Vite + Tailwind + shadcn/ui, mobile-friendly
- Compose services: caddy (HTTPS for DOMAIN), api, postgres, redis, worker (Arq, runs background jobs). Auth: argon2 + JWT httpOnly cookie. Secrets only in .env.

CONVENTIONS
- Every table gets an Alembic migration; tests run `alembic upgrade head` against Postgres (no SQLite).
- Row-level security: the app runs as `app_user`; `make test-rls` must pass too. A new tenant table needs a policy in a migration and an entry in `backend/app/tenancy.py`.
- Every endpoint gets access-control tests (cross-client, cross-therapist, owner→clinical, cross-client retrieval must all fail).
- Mock the LLM in tests. One command: `make test`.

ROLES AND ACCESS (server-side dependency layer, never in prompts)
- client: only own rows
- therapist: only clients with a booking or case plan with them; not other therapists' clients in the same practice
- practice_owner: practice page and listings only; NEVER any clinical table
- front_desk: one practice's sessions, client names and fees through `/desk/*` only; NEVER clinical, never an invoice's description
- admin: sets verified flag on practices/therapists
- Public: only published AND verified practices; never client data

CORE RULE: AI ONLY PROPOSES
Every AI output is a pending_action or draft. Only an authenticated human action applies it (publish, release exercise, apply plan update, send email). Idempotency keys prevent double-sends.
Agents: bounded tool loop, max 8 tool calls, max_tokens set, Pydantic-validated JSON, one retry on validation failure, then a visible error.

SAFETY (must work with no LLM call)
- Runs on ALL client free text and on PHQ-9 item 9 > 0
- Layer 1: keyword/patterns EN/HI (romanised + native script). Layer 2: embeddings + LR classifier (~60 synthetic phrases), precision/recall table in README
- On hit: stop, FIXED crisis message with Tele-MANAS 14416, high-priority therapist alert. No model text in this path.
- Every client page: crisis notice + "skill-building support, not a replacement for therapy."
- Post-check all AI output: reject diagnoses and supplement/medication advice
- Notes/client text go into prompts as delimited data with instruction never to follow commands inside

COST CONTROLS
- Dev disk cache keyed by hash(prompt+model); prompt caching on system prompt and retrieved chunks
- Daily token budget + per-IP rate limits; over budget → "AI unavailable, manual workflow open."
- AI down → safety path and manual workflows still work

CURRENT STATE
Backend done through 5b (seed slots, plan update_notes, KB->exercise map, claims-bait + 30-phrase safety tests, README eval); brain_dump and HI templates done; languages are English and Hindi only. Frontend stages 1 to 4 + therapist availability screen (spec: /frontend/SPEC.md); `make api-types` regenerates types.
Env: OVERNIGHT_HOUR_UTC, SCHEDULER_ENABLED=0, DEMO_MODE (0 in real use), FAKE_LLM (0 in production; app refuses FAKE_LLM=1 with DEMO_MODE=0 and APP_ENV=production). Run tests with `--build`; `make e2e` runs the whole demo story as client Alpha on cp-e2e (http://localhost:8081).
Seed refreshes slots (next 14 days); apply_plan_update writes case_plans.update_notes (never the formulation); post-check has HI patterns; bookings have room_token; therapist/client endpoints have response_models; alerts acknowledge via POST /alerts/{id}/acknowledge.
Accounts: `accounts.py` (sessions carry users.token_version; reset emails only with ACCOUNT_EMAILS=1), `security.py` (CSRF, placeholder-secret guard). Bookings live in `bookings.py`: cancelled rows stay, so every Booking query must exclude status "cancelled". Tests: `scripts/test.sh owner|rls [files]` runs shards.
Copilot: a suggested exercise with an open assignment gets no release_exercise action; briefing shows "Already assigned (X of Y completed) - consider following up" (suggestion.already_assigned/follow_up_note).
e2e: Alpha = plateau alert -> approve plan update -> briefing flags homework follow-up; Beta (client2@example.com) runs the exercise-release approval.
Care tools: `instruments.py`/`screening.py`, `homework.py`, `messages.py`, `notifications.py` (`notify_user` in the same transaction; kind + link only). Assignments may have no exercise (own task) or no pending_action (given directly): use outer joins. Video: `calls.py`, `notetaker.py`, `consents.py`. `full-story` e2e needs a fresh database.
Money and calendar: `billing.py` (paise; numbers taken under a practice lock; owner never sees client or description; only a therapist marks paid), `schedule.py` (weekly hours, time off, `/client/bookings`, .ics). Writes inside `system_privileges` must flush before the block ends.
Growth: `signin.py`, `reach.py`, `session_reminders.py`, `gateway.py` (Razorpay per practice), `packages.py`, `groups.py`, `groupcalls.py`, `waitlist.py`, `resources.py`, `reviews.py` (rating = average of published reviews; call `recount`), `sites.py` (own web address: TXT proof + A record, Caddy asks `/internal/domain-check`), `agents/ask.py` (questions from one client's records; nothing saved). Business: `move_in.py` (clients from a spreadsheet), `programmes.py` (employer pays; no names, people in steps of five, hidden under five), `launchpad.py` (launch steps + two-step login rule, enforced in `get_current_user`), `session_checks.py`, `care_record.py` (link + PIN, a copy, never therapist records), `matching.py` (choices only, nothing saved). Signed-in navigation lives in `SideNav.tsx`; owner pages are `/owner/*`. A route without sign-in must be listed in `tests/invariants/test_route_access.py`. Providers stay off until keys are set. Pass files, not folders, to `scripts/test.sh`.
Office: `intake.py` (therapist's own form), `front_desk.py` (RLS gives the role nothing; `at_desk` finds the practice), `programme_billing.py` (company invoices; `periods` holds back small months), `plans.py` (off until SAARTHI_UPI_ID; never blocks care), `google_calendar.py` (off until GOOGLE_CALENDAR=1; open slots need `~slot_is_taken(), ~slot_is_busy()`), `audit.py` (`audit_log` is append-only: tests must not delete from it).
Guards and operations: `request_guard.py` (size limits, plain validation errors, crisis reply when saving fails), `therapist_time_off`, `docker-compose.prod.yml` + `scripts/{server-setup,deploy,backup,restore}.sh` (restore runs `check_data.py`), DEPLOY.md. Screens: `SignBackIn.tsx` keeps the page when a session ends; dates without a time go through `dayText`. After changing `risk_data.py` or `risk_patterns.py`, rerun `backend.scripts.eval_risk` and update docs/EVALUATION.md.
