# 0002. Redis and the job queue

Status: accepted. Arq confirmed in M1-06: synchronous handlers run in a thread via `asyncio.to_thread`, retries and backoff map onto Arq's `Retry`, and a burst-mode worker made the whole queue testable in-process.

## Context
Launch runs use FastAPI `BackgroundTasks`, scheduled work uses an in-process APScheduler guarded by a Postgres advisory lock, rate limits are an in-memory deque, and the token budget and LLM cache are local files. None of this survives a second API process, a restart mid-job, or a move to containers on separate hosts. We need shared counters, retryable jobs with a dead-letter state, and visible job status, without adding operational weight a small team cannot run.

## Decision
Add Redis 7 as the shared store for rate limits, budgets, the LLM response cache (non-clinical agents only) and the job queue. Use **Arq** as the queue library, with a Postgres `jobs` table as the source of truth for status and dead-lettering. Redis is not a system of record: nothing clinical is stored in it, and Postgres remains authoritative.

Redis is optional at runtime. With `REDIS_URL` empty or Redis down, `/health` still returns 200 with `redis: down` or `disabled`; the safety path and manual workflows never call Redis, rate limits fall back to per-process counters, and AI features report "AI unavailable, manual workflow open." rather than failing open on budgets.

## Budgets and cache
Token usage is recorded per day, practice, agent and model in Postgres (`llm_usage`, counts only) and mirrored in Redis counters that are re-seeded from Postgres when missing, so a Redis restart cannot reset a budget. If usage cannot be read, AI is treated as over budget. Replies are cached in Redis only for non-clinical agents; clinical agents' replies contain client material and are cached only when `APP_ENV=development`.

## Job model (M1-06)
Each job is a `jobs` row (kind, status, attempts, max tries, redacted last error, identifiers-only payload); Arq only delivers `run_job(job_id)`. Statuses: queued, running, retrying, succeeded, dead. `dead` is the dead-letter state: admins list and requeue it (audited), and a creator can read only their own jobs. Delivery is at-least-once, so handlers must be idempotent; claiming a job is an atomic `UPDATE ... WHERE status IN (queued, retrying)`, which makes redelivery harmless. If Redis is down at enqueue time the row waits in `queued` and a once-a-minute sweeper in the worker delivers it, and also recovers jobs left `running` by a crashed worker.

## Outbox (M1-07)
Anything that leaves the system goes through a transactional outbox (`outbox_events`): the event is written in the same transaction as the change that caused it, sent right after commit, and retried by a relay in the worker if a crash or an outage got in the way. Email (reminders, invitations, the contact form) retries with backoff and goes `dead` after six tries or when the recipient is refused; DNS writes are recorded and idempotent but never retried in the background, because the owner confirmed them and sees the result. Delivery is at-least-once: a process that dies after the provider accepted a message but before it was recorded will send it again. Message bodies and one-time links are scrubbed from the row once the event is final. Outbound webhooks are not built yet; they will join the outbox when the first one is needed.

## Options considered
- **Arq:** small, Redis-only, retries and backoff built in, cron support. Async-native, so our synchronous SQLAlchemy code runs in a thread pool. Chosen.
- **RQ:** synchronous and simple, a natural fit for sync code, but no built-in cron and weaker retry and backoff controls.
- **Celery:** most features, but a heavy dependency and configuration surface for our needs.
- **Postgres-only queue (`SKIP LOCKED`):** no new service, but rate limits and budgets still need a fast shared counter, and polling load lands on the primary database.
- **Keep APScheduler and BackgroundTasks:** cheapest, but loses work on restart and cannot scale past one worker.

## Consequences
- One more compose service (`redis`, append-only persistence, no published port) and, in AWS, ElastiCache.
- Dead-lettering and job status are implemented by us on top of Arq, in Postgres.
- APScheduler is gone (M1-08): the worker's cron queues the nightly check (one job per therapist) and reminders, keyed by date, so two workers or a restart cannot run them twice. Cron is on only where `SCHEDULER_ENABLED` is not 0.
- Launch runs, session-note embedding, the overnight check and reminders are jobs. The API process never embeds or runs an agent for a scheduled or background task; in tests `JOBS_INLINE=1` runs jobs in-process.
- If the M1-06 spike shows the async/sync bridge is a problem, this ADR is superseded by one choosing RQ.
