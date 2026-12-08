# ADR 0004: Background jobs: Celery tasks and their tenant contract

**Status:** Accepted · **Date:** 2026-12-07 · Lead decision (P0-9)

## Context
Email was sent inline in the request. A magic-link request for a known address waited for
SMTP and one for an unknown address didn't, so response time revealed which addresses exist.
The admin "notify on cancel" flag was ignored and acknowledging a booking sent nothing. The
dev compose already had a `worker` service pointing at a missing `app.workers`. ADR 0001 §8
says only that jobs carry `tenant_id`; it doesn't say how a job, which has no Host header,
reaches its tenant's database.

## Decision
**A minimal Celery app (`app.workers`) on the existing Redis sends all email.** The API only
queues.

- **Broker:** `REDIS_URL`, JSON only, no result backend (nobody waits for a result).
  `acks_late`: a worker that dies mid-job gets it redelivered (an email may go out twice;
  that beats never). Celery's queue keys (`celery`, `_kombu.*`, `unacked`) are shared
  infrastructure, not tenant data, and carry no tenant prefix; every payload carries the
  tenant instead.
- **Payload contract (every task):** keyword arguments, JSON strings only:
  `tenant_id`, `hostname`, then row IDs (`user_id`, `booking_id`). The API builds the first
  two from the **resolved** tenant (`app.workers.enqueue.tenant_payload`), never from the
  request body, query or other client input. No addresses, names, tokens or free text: the job reads
  them from the tenant's database. A test checks every task's signature.
- **How a job reaches its tenant** (`app.tenancy.jobs.JobTenancy`): one control-plane query
  for an `active` tenant with that ID **that also owns that hostname**. If none (suspended,
  dropped, hostname removed since queueing), the job is dropped and logs the tenant ID.
  Its session comes from the same engine registry as `get_db`, so it connects as that tenant's
  own role (ADR 0001 §4). The hostname is checked because email links use it
  (`public_base_url`), and a mismatch must never produce a link to another tenant's host.
  The tenant-engine AST guard now covers all of `app/` except `app/tenancy`.
- **Magic link:** the request applies the rate limits (ADR 0003), looks the address up, and
  queues `email.magic_link` with `user_id` (or `null` for an unknown address) and returns.
  Both cases do the same work in the request. The worker issues the token
  (`t:<tenant_id>:magic:<token>`, 15 min) and sends it, so the token never travels through
  the queue; a `null` job does nothing.
- **Booking emails:** acknowledge queues `email.booking_confirmation` (only when the
  booking wasn't already acknowledged, so a repeated acknowledge sends nothing); an admin cancel with
  `send_email: true` queues `email.booking_cancellation` (the owner's own cancel queues
  nothing). Both re-check the booking's state when they run. Times are shown in the
  location's timezone. The booking change is committed first; if queueing then fails, the
  request still succeeds and the error is logged with IDs.
- **Failures:** `send_email` turns every SMTP/TLS/socket error into `EmailDeliveryError`
  ("email not sent: <class> (SMTP <code>)"), raised with no chained exception, because server
  replies echo addresses. Tasks retry it with exponential backoff and jitter (magic link: 3
  retries, capped at 60 s, because a link is only useful for a few minutes; booking mail: 5,
  capped at 10 min). Connection-class errors (`OSError`, SQLAlchemy `OperationalError` /
  `InterfaceError`, Redis `ConnectionError` / `TimeoutError`: database, Redis or network
  briefly unavailable) are re-raised as `TransientJobError("job failed: <class>")` and
  retried the same way. Any other error is re-raised as `JobFailed("job failed: <class>")`,
  not retried. Both are raised with nothing chained, because Celery logs a failing task's
  exception and database errors quote statements and row values.
- **Event loop:** job bodies are async (shared code with the API). Each worker process keeps
  one event loop (`app.workers.loop.run`), because pooled asyncpg/Redis connections belong to the
  loop that opened them. **Constraint:** jobs must run on one thread per process, so the
  worker pool must be `prefork` (the default) or `solo`. `StartupChecks` refuses `threads`,
  `eventlet` and `gevent`, whose jobs would share the pools across loops. (The loop is
  also kept per thread, so a stray second thread gets its own loop instead of re-entering
  a running one.)
- **Startup:** the worker runs the app's startup checks (`assert_safe_to_start`, master
  secret, read-only control-plane role) in a bootstep and refuses to start on a problem.
  Production also refuses to start (API and worker) without `SMTP_HOST`, unless
  `ALLOW_NO_SMTP=true`. `SMTP_USE_TLS` enables implicit TLS (port 465) instead of STARTTLS.

## Alternatives considered
- **FastAPI `BackgroundTasks`:** no separate process, but runs in the API process after the
  response, so there are no retries and jobs are lost on restart. Rejected.
- **Email address in the magic-link payload** (the worker does the lookup): personal data in
  the broker and in Celery's internal request context. Rejected for the user ID.
- **Remove the worker service:** leaves the timing difference and the TODO emails. Rejected.

## Consequences
- **+** Magic-link requests no longer wait for SMTP. Known and unknown addresses take the
  same path. Admin emails work. SMTP outages are retried, not lost.
- **−** One more process to run and monitor. Without a running worker, nobody can log in.
  Redis is now also the job queue, so a Redis outage stops logins (it already did through
  rate limits and sessions).
- **−** Production compose and deploy (P2-3) must add a worker with the API's environment.
- Tests replace the broker (`jobs` fixture) and by default run each queued job in-process
  through the real job body with a test `JobTenancy`.
