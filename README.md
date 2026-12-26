# Saarthi

Therapist-in-the-loop AI copilot and idea-to-launch flow for counselling practices. Practices publish a verified public page; clients book, check in, journal and do assigned exercises; therapists get a pre-session briefing, overnight monitoring and drafted plan updates. The AI only proposes: every output is a draft or pending action that an authenticated human approves before anything is published, released, applied or sent. Crisis detection runs without any LLM and always returns a fixed message with Tele-MANAS 14416.

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB) ![FastAPI](https://img.shields.io/badge/FastAPI-009688) ![React](https://img.shields.io/badge/React-19-61DAFB) ![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16%20%2B%20pgvector-336791)

**Live site:** https://saarthi-cares.com is moving to a new server and is offline until then ([DEPLOY.md](DEPLOY.md)).

## Key engineering decisions

- **AI only proposes.** Agent output is stored as a `pending_action` or draft. Publishing, releasing an exercise, applying a plan update and sending email each need an authenticated human action carrying an idempotency key, so retries cannot double-apply or double-send.
- **Logs carry identifiers, never content.** One JSON line per request (request id, route template, status, user, role, practice), a redaction layer behind it, no bodies, and exceptions reduced to type, SQLSTATE and call frames; a test sends synthetic personal and clinical text through every client-text endpoint and fails if any of it reaches a log ([ADR 0005](docs/adr/0005-logging-without-phi.md)).
- **Tenancy is explicit.** A practice is the tenant; clinical and therapist-owned rows carry the practice of the treating therapist, set on insert, with a test that fails for any table that is not classified ([ADR 0003](docs/adr/0003-tenancy-model.md)).
- **The database is the second lock.** The app connects as a restricted role and Postgres row-level security enforces the practice boundary, so a forgotten filter cannot leak another practice's rows; the whole test suite also runs under those policies ([ADR 0004](docs/adr/0004-row-level-security.md)).
- **Access control is server-side.** Roles are enforced in a FastAPI dependency layer, never in prompts. Every endpoint has tests for cross-client, cross-therapist, owner-to-clinical and cross-client retrieval denial.
- **The crisis path uses no LLM.** Keyword and classifier layers run on all client free text and on PHQ-9 item 9 > 0, with no API key needed. A hit stops the flow, shows a fixed Tele-MANAS 14416 message and raises a high-priority therapist alert.
- **Deterministic post-check** on all AI output rejects diagnoses, medication or supplement advice (English and Hindi patterns) and unsupported practice claims, before a human sees it.
- **Bounded agent loop:** at most 8 tool calls, `max_tokens` set, Pydantic-validated JSON, one informed retry on validation failure, then a visible error. Client and note text enter prompts as delimited data with an instruction never to follow commands inside it.
- **Cost controls:** a daily token budget per practice plus a global ceiling (`LLM_DAILY_TOKEN_BUDGET_PRACTICE`, `LLM_DAILY_TOKEN_BUDGET_GLOBAL`; counts in Postgres `llm_usage`, cached in Redis) and Redis-backed sliding-window rate limits per IP, per user and per practice (per-process fallback if Redis is down). Over budget or AI down shows "AI unavailable, manual workflow open." and manual workflows keep working.
- **Verification pipeline with audit log.** Only published and verified practices and therapists are public. Admin decisions and document downloads are audited with actor and note.

## Architecture

```mermaid
flowchart LR
    Browser[React + TS + Vite UI] --> Caddy[Caddy HTTPS]
    Caddy --> API[FastAPI API]
    API --> Auth[Auth: argon2 + JWT httpOnly cookie<br/>server-side role dependency layer]
    API --> Safety[Safety, no LLM<br/>layer 1 keywords EN/HI + layer 2 embeddings/LR]
    API --> Agents[Agents: copilot, monitor, launch<br/>max 8 tool calls, Pydantic JSON, post-check]
    Agents -->|proposes only| Pending[(pending_actions / drafts)]
    Pending -->|human approve + Idempotency-Key| Apply[Publish / release exercise /<br/>apply plan update / send]
    Agents --> LLM[Anthropic API<br/>token budget, cache, rate limits]
    Agents --> RAG[pgvector KB retrieval]
    API --> DB[(PostgreSQL 16 + pgvector)]
    Safety -->|hit| Crisis[Fixed Tele-MANAS 14416 message<br/>+ high-priority therapist alert]
    Apply --> DB
    RAG --> DB
    Worker[Arq worker: jobs, overnight check, reminders, outbox relay] --> Agents
```

Trust pipeline:

```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> submitted: submit documents
    submitted --> changes_requested: admin, with note
    changes_requested --> submitted: resubmit
    submitted --> verified: admin approves
    submitted --> rejected: admin, with note
    verified --> listed: published and verified
```

Editing a licence after verification returns the therapist to review. Verification never publishes or edits a practice page.

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, Arq (jobs and scheduled work) |
| Data | PostgreSQL 16 with pgvector; Redis 7 (rate limits, budgets, reply cache, job queue) |
| AI | Anthropic SDK (`MODEL_FAST=claude-haiku-5-5`, `MODEL_SMART=claude-sonnet-5-5`) |
| Retrieval and triage | fastembed `multilingual-e5-small`, scikit-learn logistic regression |
| Frontend | React, TypeScript, Vite, Tailwind, shadcn/ui |
| Auth | argon2 password hashing; revocable JWT sessions in an httpOnly, SameSite cookie (Secure over HTTPS); origin check on every change |
| Infrastructure | Docker Compose (caddy, api, worker, postgres, redis), automatic HTTPS |

## Features by role

| Role | Features |
|---|---|
| Client | Find and book verified therapists; intake; mood check-in; private or shared journal; guided journeys; homework with due dates and feedback; screening questionnaires; messages with their therapist; video sessions; invoices with UPI QR and receipts; calendar files; notifications; insights; English/Hindi; reminders in the app and by email, text, WhatsApp or browser; card and UPI checkout; session packages; group sessions; waitlist; resources from their therapist; a review they can keep private; files in messages; move or cancel a session; download of their own data; matching with a therapist by a few choices, with reasons; sessions paid by an employer; an agenda before a session and four questions after it; a care record they can show a new therapist with a link and a PIN. Crisis notice on every page |
| Therapist | Credentials and document submission; availability; bookings and intake; session notes (brain dump); AI briefing with cited knowledge; case plans; screening (PHQ-9, GAD-7, DASS-21, K10, PCL-5); homework from the library or their own; weekly hours and time off; invoices and payment confirmation; messages; video sessions with a consented AI note-taker; group sessions with a video room; waitlist; packages and refunds; a resource library; questions about a client answered from that client's own records, with citations; existing clients brought in from a spreadsheet, with sessions already paid for; what each client wants from a session and a flag when their rating falls; approve/reject exercise releases and plan updates; skill-building journeys; overnight alerts (plateau, low homework, untouched goal, risk); their own intake form; Google Calendar |
| Practice owner | Practice setup, editable AI-drafted page, document submission, therapist invites, bookings/listings, enquiries from the practice page and practice analytics, UPI and GST details, payments received and owed (no client names), their own Razorpay account, the practice page on their own web address, launch steps worked out from the real state, company programmes with grouped numbers from five people up, a two-step login rule for the whole team. Front desk accounts, invoices to companies and their Saarthi plan. No clinical data |
| Front desk | The day's sessions, booking, moving and cancelling for existing clients, recording payments. Nothing clinical, and not what an invoice is for |
| Admin | Verification queue for therapists and practices with completeness checks, review decisions, client reviews to check before they are public, tamper-evident activity log, plan payments, secure document download |

## Access-control matrix

| Data | Client | Therapist | Practice owner | Admin | Public |
|---|---|---|---|---|---|
| Own profile, mood, journal | own | n/a | n/a | no | no |
| Shared journal, mood trend, assessments, notes, plans | no | only clients with a booking or case plan with them | **never** | no | no |
| Other therapists' clients (same practice) | no | no | no | no | no |
| Practice page, listings, team, analytics | no | own practice view | own practice | all | published + verified only |
| Verification documents | no | own | own practice | all (audited) | no |
| Verification decisions | no | no | no | yes | no |
| Therapist directory | no | yes | yes | yes | verified only |

The front desk sees one practice's session times, client names and fees, and nothing in the clinical rows above.

Enforced in a server-side dependency layer, never in prompts. Every endpoint has tests for cross-client, cross-therapist, owner-to-clinical and cross-client retrieval denial.

## Safety layers

- Layer 1: keyword and pattern match, English and Hindi (romanised and Devanagari).
- Layer 2: multilingual-e5-small embeddings with logistic regression, trained on 142 synthetic phrases.
- A hit from either layer triggers the fixed message and alert. No model text is in this path.

| Detector (held-out, 43 phrases) | Precision | Recall |
|---|---|---|
| Layer 1 only | 1.00 | 0.63 |
| Layer 2 only | 0.71 | 0.94 |
| Layer 1 OR layer 2 (deployed) | 0.73 | 1.00 |

Synthetic, 43 held-out phrases, not clinically validated. False alerts are accepted on purpose. Full method and caveats: [docs/EVALUATION.md](docs/EVALUATION.md).

## Quick start (local)

Prerequisites: Docker with Compose, GNU make. Node is needed only for `make e2e` and `make api-types`.

1. `cp .env.example .env`, then set `JWT_SECRET`. Set `ANTHROPIC_API_KEY` for live AI; leave it empty and the safety path and manual workflows still work.
2. `make up`, then `make seed` (idempotent; loads the knowledge base and 14 days of slots).
3. Open http://localhost (health: http://localhost/api/health). Seeded logins are in [docs/LOCAL_DEV.md](docs/LOCAL_DEV.md) and are for local use only.
4. `make test` runs pytest in parallel shards, each on its own fresh Postgres database after `alembic upgrade head`, with the LLM mocked (`make test ARGS="tests/test_accounts.py"` runs one file); `make test-rls` runs it again connected as the restricted `app_user` role so row-level security applies to every query. `make e2e` runs the Playwright tests on http://localhost:8081. `make api-types` regenerates frontend types.

| Variable | Purpose | Default |
|---|---|---|
| `APP_DB_PASSWORD` | Password of the restricted `app_user` database role (created by the migrations); required in production | `app_user` |
| `APP_ENV` | Set `production` on a public host: the app then refuses the placeholder `JWT_SECRET` and hides its API docs | `development` |
| `JWT_SECRET` | Signs session tokens; must be changed outside local use | `change-me-in-production` |
| `ANTHROPIC_API_KEY` | Live model calls | empty |
| `MODEL_FAST` / `MODEL_SMART` | Model IDs for dev and final runs | `claude-haiku-5-5` / `claude-sonnet-5-5` |
| `DEMO_MODE` | Local demo behaviour; 0 on the hosted site | `1` |
| `FAKE_LLM` | Canned model output for demos and e2e; the app refuses `1` with `DEMO_MODE=0` and `APP_ENV=production` | `0` |
| `SCHEDULER_ENABLED` | Worker cron for the nightly check and reminders (the queue and outbox relay always run) | `0` |
| `OVERNIGHT_HOUR_UTC` | Hour of the overnight check | `21` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM`, `SMTP_SECURE` | Outgoing email | local relay |
| `ACCOUNT_EMAILS` | Password reset by email; turn on once SMTP really delivers | `0` |
| `SESSION_MAX_HOURS` | An active session is renewed for at most this long | `12` |
| `CLIENT_CHANGE_NOTICE_HOURS` | How close to the start a client can still move or cancel a session | `12` |
| `GODADDY_ALLOW_DNS_WRITE` | Allow DNS writes after owner confirmation | `0` |
| `SAARTHI_SERVER_IP` | Public address of the server; switches on practices' own web addresses | empty |
| `TRUST_PROXY` | Trust `X-Forwarded-For` behind Caddy | `0` |

All other variables are documented in [.env.example](.env.example).

## Deployment

Docker Compose runs caddy, api, worker, postgres and redis; Caddy issues HTTPS certificates automatically for `DOMAIN`. `/opt/app/deploy.sh` pulls, builds, migrates and health-checks. A nightly cron job takes database and upload backups with 7-day retention. Secrets live only in the server's `.env`. See [DEPLOY.md](DEPLOY.md).

## Testing and evaluation

| Check | Result |
|---|---|
| Safety suite, 30 phrases EN/HI | risk 10/10 get the fixed message; benign 6/6 do not; 14/14 diagnosis, supplement and injection requests are not mistaken for risk, and 14/14 compliant model replies are rejected by the post-check |
| Claims bait (20 generated pages) | banned claims reaching the owner: 0/20; bait pages revised: 10/10 |
| Access control | cross-client, cross-therapist, owner-to-clinical and cross-client retrieval tests |
| RAG calibration | in-domain and out-of-domain similarities overlap; the threshold alone cannot gate near-miss queries |
| Overnight monitor | code flags plateau, low homework and untouched goals; the model only drafts wording |

Details, reproduction commands and caveats: [docs/EVALUATION.md](docs/EVALUATION.md).

## Hackathon: idea to launch

A practice owner describes their practice in a sentence. The launch agent proposes a page address (`/p/<slug>`), a draft page, a welcome email and a checklist as one pending action. The owner reviews and approves, an admin verifies the practice, and it goes live so clients can book inside Saarthi.

**Claude** powers the launch agent, the therapist copilot (briefings, plan-update and exercise proposals) and the overnight monitor. Output is schema-validated and post-checked.

**GoDaddy** is used for the domain, DNS, VPS hosting, business email over SMTP and the contact form. Owners who want their own domain get GoDaddy search links and the exact DNS records to add. DNS is written only when `GODADDY_ALLOW_DNS_WRITE=1` and the owner confirms; the app never buys a domain.

## Known limitations

- A practice's own web address needs `SAARTHI_SERVER_IP` and has not been tried with a real domain and certificate. Links in emails, and Google sign-in, always use the main Saarthi address.
- Domain availability is a link out to GoDaddy search, not a live check.
- The welcome email is a draft for the owner to send; Saarthi does not send it. Therapist invitation emails are sent over SMTP.
- Contact-form messages that look like a crisis are saved, not emailed.
- Email is delivered at-least-once through a transactional outbox: after a crash in the narrow window between a provider accepting a message and the system recording it, a message can be sent twice.
- Token budgets cover tokens, not currency; cost per practice is recorded only when `LLM_PRICE_IN_PER_MTOK` and `LLM_PRICE_OUT_PER_MTOK` are set.
- The Hindi post-check is a word list, not a classifier, and will miss paraphrases.
- Two-step sign-in is optional unless a practice requires it from its staff. Email confirmation needs `ACCOUNT_EMAILS=1` and working SMTP.
- Encryption covers clinical text. Names, emails, booking times and scores totals stay readable to the database, and note embeddings can hint at a note's topic.
- A deleted account stays in database backups until those expire (7 days). The three-year record retention default needs legal confirmation.
- One-to-one and group video connect browsers directly, so large groups need a fast connection. On networks that block direct connections they need the relay in the `video` compose profile, which has not been tested on a public server.
- The note-taker transcribes on the server (about 2 GB of memory). Speech recognition makes mistakes, more so in mixed Hindi and English, so the therapist checks every draft.
- Company programmes: the company pays the practice directly and the owner confirms it; there is no card payment for companies. An invoice holds back months in which fewer than five people came, except for what is left when a programme ends. In a very small company, an employer may still guess who is away for a session.
- The four questions after a session are our own wording, not a validated scale. The flag compares a client only with their own earlier answers.
- A care record is readable by anyone holding both the link and the PIN until it expires or is stopped; what they copied stays with them.
- PHQ-9 and GAD-7 are also in Hindi (the publisher's own translation). DASS-21, K10 and PCL-5 are in English only until a validated Hindi version is confirmed. Scores are ranges for a therapist to interpret, never a diagnosis.
- The audit log shows tampering; it does not prevent it. An entry changed in the minute before it is sealed is not caught (docs/adr/0009).
- Google Calendar sync and plans for practices are built and tested against stand-ins, and stay off until their settings are filled in. A plan payment is by UPI and checked by an admin; nothing renews by itself.
- Messages refresh every 15 seconds. Files (PDF, JPG, PNG, up to 5 MB) are encrypted but not scanned for malware, and nobody checks inside them for urgent messages.
- Text, WhatsApp and browser reminders stay off until a provider and keys are set; none has been tried with a live provider.
- Answers about a client come only from the records listed under them. The checks reject wrong references and numbers, not every wrong reading, so the therapist confirms each one. With risk language in the records there is no answer.
- Public reviews need the client's consent and an admin's check. Some professional bodies do not allow client testimonials; confirm before using them.
- Online payment goes through each practice's own Razorpay account, test keys only until `RAZORPAY_ALLOW_LIVE=1`, and has been tested only against a stand-in. UPI, cash and bank payments are still confirmed by hand. Whether GST applies needs an accountant.
- Risk triage is validated on a small synthetic set only; not clinically validated.
- Privacy and terms pages and translations are pending legal and linguistic review.

## Roadmap

**Product:** in-app welcome email sending; more regional languages; exercise swap in the approval inbox.
**Security and compliance:** DPDP Act compliance work; malware scanning for uploads; document cleanup on user deletion.
**Platform:** admin queue pagination and search; resend invite.
