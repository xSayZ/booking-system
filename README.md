# Booking platform (working name TBD)

Multi-tenant SaaS for booking rooms, simulation labs, equipment and training sessions in
Nordic public healthcare.

```bash
cp infra/.env.example infra/.env
docker compose -f infra/docker-compose.dev.yml up
# app http://demo.localhost:3000 · API docs http://localhost:8000/api/docs · mail http://localhost:8025
```
`up` creates and seeds a `demo` tenant (service `tenant-bootstrap`, idempotent). The tenant
comes from the host name, so plain `http://localhost:3000` gets 404s from the API. Sign in
with a magic link (e.g. `admin@example.org`); the `worker` service (Celery) sends it to
Mailhog. Restart `worker` after changing backend code (it has no hot reload).

| Doc | |
|---|---|
| [CLAUDE.md](CLAUDE.md) | Architecture, rules, commands, and the agent team workflow |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Phased backlog. Phase 0 must be done before any pilot |
| [docs/COMPLIANCE.md](docs/COMPLIANCE.md) | GDPR, NIS2, WCAG/DOS, procurement baseline |
| [docs/adr/](docs/adr/) | Architecture decisions |

**Agent team** (Claude Code): `.claude/agents/` defines `programmer`, `reviewer` and `designer`.
Run `/deliver P0-1` to take a roadmap item through spec → build → review.

**CI/CD:** `.github/workflows/ci.yml` runs on every PR: lint, tests on real Postgres, migration
drift, dependency and secret scanning, image builds. `cd.yml` deploys `main` to staging and
`v*` tags to production (with approval).

## Configuration

The backend reads all configuration from environment variables into one `Settings` object
(`backend/app/core/config.py`). For dev values, see `infra/.env.example`.

| Variable | Default | |
|---|---|---|
| `APP_ENV` | `production` | `development` or `production`. Production refuses dev defaults; dev compose sets `development` |
| `SECRET_KEY` | none (dev: built-in) | HMAC key for the pseudonymised rate-limit keys, at least 32 bytes. Production refuses a missing, short or repo-default value, at startup and on every use. (Sessions are opaque Redis sessions in an httpOnly cookie, [ADR 0003](docs/adr/0003-sessions.md); no JWTs) |
| `MAGIC_LINK_RATE_PER_EMAIL`, `MAGIC_LINK_RATE_PER_IP`, `MAGIC_LINK_RATE_WINDOW_SECONDS` | `5`, `300`, `900` | Magic-link requests allowed per address and per client IP, per tenant and window. The per-IP limit is high on purpose: hospital networks NAT all staff behind one address. Over the limit: 429 with `Retry-After` |
| `TRUSTED_PROXY_HOPS` | `0` | Reverse proxies in front of the app that append to `X-Forwarded-For`. `0` ignores the header (client IP = TCP peer). Behind nginx, set `1` or every client shares one per-IP limit (ADR 0003); production logs a startup warning while it is `0` |
| `TENANT_DB_MASTER_SECRET` | none | Derives tenant DB passwords, at least 32 bytes everywhere. Production refuses the compose dev default |
| `CONTROL_DATABASE_URL` | `control_app@db/booking_control` | App's read-only control-plane connection. Production refuses the compose dev password |
| `CONTROL_APP_DB_ROLE`, `CONTROL_APP_DB_PASSWORD` | `control_app`, none | Set by the control-plane migrations (CLI). Production refuses the compose dev password |
| `TENANT_DB_HOST`, `TENANT_DB_PORT`, `TENANT_DB_MAX_ENGINES` | `db`, `5432`, `50` | Default tenant cluster and engine LRU cap |
| `BASE_URL` | `http://localhost:3000` | Scheme and port of links in emails (the host is always the tenant's) |
| `CORS_ORIGINS` | empty | Comma-separated origins allowed cross-origin with credentials. `*` is refused. Empty means same-origin only (ADR 0001) |
| `REDIS_URL` | `redis://redis:6379` | Sessions, locks, rate limits, and the Celery broker for background jobs ([ADR 0004](docs/adr/0004-background-jobs.md)) |
| `SMTP_HOST`, `SMTP_PORT` | empty, `587` | Email is sent by the Celery worker. Production refuses to start without `SMTP_HOST` (magic link is the only login) unless `ALLOW_NO_SMTP=true`. Without it (dev, or the opt-out), no email is sent and only a notice (no recipient or content) is logged |
| `ALLOW_NO_SMTP` | `false` | Explicit opt-out: production starts without `SMTP_HOST`. Nobody can then log in by magic link |
| `SMTP_STARTTLS` | `true` | Production refuses `false` when `SMTP_HOST` is set (magic links are bearer credentials), unless `SMTP_USE_TLS` is on. Dev compose sets `false` (Mailhog has no TLS) |
| `SMTP_USE_TLS` | `false` | Implicit TLS from the first byte (SMTPS, usually `SMTP_PORT=465`) instead of STARTTLS |
| `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM` | empty, empty, `noreply@example.com` | Without a user, no SMTP AUTH is attempted |

The API and the worker (`celery -A app.workers.celery_app worker`) take the same variables.
Both check them at startup and refuse to boot on a problem, naming the variable but
never its value. SMTP failures are retried with backoff and logged by error class only,
never with the recipient. SQL statement logging (`echo`) is always off, because it would log personal
data. The tenancy CLI also reads `CONTROL_ADMIN_DATABASE_URL`, `TENANT_ADMIN_DATABASE_URL[S]`
(below), and a bare `alembic` reads `DATABASE_URL` (development only).

## Operating tenants (customers)

Each customer is a tenant with its own PostgreSQL database and login role
([ADR 0001](docs/adr/0001-multi-tenancy.md)). The lifecycle CLI `python -m app.tenancy`
(`--help` on each subcommand) is an operator tool: run it from a release/ops container, never
from the app. Every command is idempotent or resumable, exits non-zero on failure, and prints
IDs, slugs, host names and database names only (no personal data, no secrets).

**Environment of the CLI** (the app itself gets none of the admin URLs):

| Variable | |
|---|---|
| `CONTROL_ADMIN_DATABASE_URL` | control plane, as its owner (the CLI writes tenants and hostnames) |
| `TENANT_ADMIN_DATABASE_URL` | admin of the default tenant cluster (creates/drops databases and roles) |
| `TENANT_ADMIN_DATABASE_URLS` | JSON `{"<db_host>": "<admin URL>"}` for tenants on other clusters |
| `TENANT_DB_HOST`, `TENANT_DB_PORT`, `TENANT_DB_MASTER_SECRET` | same values as the app |

The app reads the control plane through `CONTROL_DATABASE_URL` as the read-only `control_app`
role (created by the control-plane migrations, password `CONTROL_APP_DB_PASSWORD`). It refuses
to start if that role is privileged or can write the control plane.

### Onboarding a customer
1. Pick a slug (`region-x`, becomes database and role `tenant_region_x`) and the host name(s)
   the customer will use; point DNS at the platform.
2. Create the tenant (database + role, migrations to head, settings row, first admin):
   ```bash
   python -m app.tenancy create --slug region-x --name "Region X" \
     --host boka.region-x.se --admin-email it-contact@region-x.se
   ```
   The tenant stays `provisioning` (never served) until every step has succeeded, then
   becomes `active`. If it fails half-way, fix the cause and rerun the same command.
   Registration starts `closed`; the first admin signs in with a magic link on the new host.
3. **Dedicated cluster** (premium / data residency): add `--db-host <cluster host>` and put
   that cluster's admin URL in `TENANT_ADMIN_DATABASE_URLS`. The app reaches it with the same
   `TENANT_DB_PORT` and derived password.

**Managed clusters (no superuser).** The admin role needs `CREATEDB` and `CREATEROLE`; it makes
itself a member of each tenant role it creates (needed to own and later drop the database).
Provisioning revokes `CONNECT`/`TEMPORARY` from `PUBLIC` on `postgres`, the admin's database
and the control plane, then checks with `has_database_privilege` that no tenant role can
connect to them. An admin that doesn't own those databases can't revoke, and `create` stops
with `REVOKE CONNECT did not take effect`. Have the owner (the provider's master user) run
`REVOKE CONNECT, TEMPORARY ON DATABASE <db> FROM PUBLIC` for each listed database, then rerun.

**Other non-superuser roles** (metrics exporters, backup agents):
because `PUBLIC` can't connect to tenant databases, `postgres` or the control plane, each such
role needs an explicit grant on every database it uses, e.g.
`GRANT CONNECT ON DATABASE tenant_region_x TO backup_agent;` (plus `pg_read_all_data` or
table grants as the tool requires). Re-provisioning keeps such grants. Add the grant to your
onboarding checklist for every new tenant.

### Releases
Migrate every tenant database (all statuses), one by one, with a per-tenant report:
```bash
python -m app.tenancy migrate --all          # non-zero exit if any tenant failed
python -m app.tenancy migrate --tenant region-x             # one tenant
python -m app.tenancy migrate --tenant region-x --revision -1 --allow-downgrade  # roll back
```
A failing tenant doesn't stop the others; the release step fails and the report names it.
Tenants are briefly on different versions, so migrations must be expand/contract.
A target below a tenant's current revision is a downgrade and can destroy data (dropped
tables and columns): `migrate` refuses it, before touching any tenant, unless you pass
`--allow-downgrade`. Take an export first. `--revision base`, or a `-N` that reaches base
(while the schema is the single baseline revision, `-1` does), is refused outside development.

**Tenant schema baseline (P0-4).** The pre-production tenant history was squashed into one
revision, `0001_tenant_baseline`, whose schema is identical to the retired head
`d2b0_drop_instance_id`. `migrate` restamps a database still at `d2b0_drop_instance_id` to
the baseline automatically (it prints `restamping retired revision ...`). Without the CLI:
`alembic -x tenant=<slug> stamp --purge 0001_tenant_baseline`, but only on a database at
`d2b0_drop_instance_id`. A database at an older retired revision still has `instance_id`
columns: `migrate` refuses it; recreate it (dev data only, there was no production then).
Every migration's `downgrade()` must undo everything its `upgrade()` created, enum types
included: `tests/test_migrations.py` downgrades a scratch tenant DB to base, fails on any
leftover table, sequence, index, function or enum type, and upgrades again.

### Suspending
`python -m app.tenancy suspend --slug region-x` takes the host offline (404) within 60 s
(resolver cache); `activate` undoes it. Data is untouched.

### Offboarding a customer
1. **Suspend** the tenant and wait at least 60 s, so no app instance still writes to it.
2. **Export** everything in an open format (one UTF-8 CSV per table plus `manifest.json` with
   row counts and SHA-256 per file; timestamps in UTC):
   ```bash
   python -m app.tenancy export --slug region-x --out /secure/region-x-2026-12-07
   ```
   The files contain personal data (staff names, emails): they are created readable by their
   owner only. Store them encrypted, hand them over through an agreed secure channel, and
   delete them when the contract's retention period ends.
3. **Retention period** as agreed in the contract (ADR 0001 §10). The tenant stays suspended.
4. **Drop** the database, role, hostnames and control-plane row:
   ```bash
   python -m app.tenancy drop --slug region-x --confirm region-x \
     --export-manifest /secure/region-x-2026-12-07/manifest.json
   ```
   `drop` refuses unless the tenant is suspended, `--confirm` repeats the slug, and the export
   is intact and still matches the database exactly (it blocks the tenant role and compares
   first; on any difference it restores access and stops: export again).
   `--no-export-i-understand` skips the export requirement (e.g. a tenant created by mistake).
5. Backups: point-in-time backups still hold the tenant's data until they expire. Record the
   drop date so the data is known to be gone after the backup retention window.
