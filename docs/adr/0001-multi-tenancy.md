# ADR 0001: Multi-tenancy model, one database per tenant

**Status:** Accepted · **Date:** 2026-12-06 · Product owner decision

## Context
Customers are Swedish regions and municipalities (healthcare). They expect strict separation
of their data, the ability to export or delete everything at contract end, and per-customer
backup and restore. The pilot code has an `instance_id` column on every table, but takes it
from request bodies and never filters on it, so today any user can reach any tenant's data.

## Decision
**Each tenant gets its own PostgreSQL database.** A separate *control-plane* database knows
which tenants exist.

```
                 ┌──────────────────────────────┐
 request ──host──▶ tenant resolver (middleware) │──▶ control-plane DB: tenants, hostnames,
                 └──────────────┬───────────────┘     DB names, status, super-admins (no staff PII)
                                │ tenant_id
                                ▼
                    engine registry (per-tenant AsyncEngine, small pool, LRU)
                                │
          ┌─────────────────────┼─────────────────────┐
          ▼                     ▼                     ▼
   tenant_<a> DB          tenant_<b> DB          tenant_<c> DB      (same schema, own DB role)
```

1. **Tenant resolution comes from the hostname** (`<tenant>.<product-domain>` or a custom
   domain), looked up in the control plane and cached. It never comes from a body, query
   param or header the client controls. Unknown or suspended host → 404.
2. **Auth is bound to the tenant.** Users live in their tenant's database. Tokens carry a
   `tid` claim, and a token whose `tid` doesn't match the resolved host is rejected (401).
   Magic-link and lock keys in Redis are prefixed `t:<tenant_id>:`.
   *(P0-7, ADR 0003: user sessions are no longer JWTs but Redis sessions under
   `t:<tenant_id>:session:`, looked up with the resolved tenant; same 401 on another host.)*
3. **Sessions come from the tenant.** `get_db` yields a session from the tenant's engine. No code
   path can obtain a session without a resolved tenant. Requests without a tenant (health,
   control-plane admin) use separate dependencies.
4. **Each tenant has its own DB role**, with `CONNECT` only on its own database. Credentials
   are never kept in the control-plane table (for now derived from one master secret; see
   "Tenant databases and credentials" below). A bug in tenant routing then fails on authentication
   instead of reading the wrong tenant's data.
5. **Placement:** all tenant databases start on one managed EU cluster. The control plane
   stores a DSN per tenant, so a customer can be moved to a dedicated cluster (premium /
   data-residency requirement) without code changes.
6. **Connection pooling:** small per-tenant pools (e.g. size 2, overflow 3) with an LRU cap on
   open engines, plus PgBouncer (transaction mode) in front of the cluster before ~50 tenants.
7. **Migrations:** one Alembic history, applied to every tenant DB by a runner
   (`python -m app.tenancy migrate --all`). The release step fails if any tenant fails. Tenants
   are briefly on different versions during a rollout, so migrations must be
   **expand/contract** (backwards compatible with the previous app version). The control plane
   has its own separate Alembic history.
8. **Background jobs** (Celery) carry `tenant_id` explicitly in every task payload.
   *(P0-9, ADR 0004: plus the request's hostname; the job resolves the pair in the control
   plane and gets its session from the registry.)*
9. **`instance_id` columns become redundant** inside tenant databases and get dropped in P0-2
   (the API stops accepting them right away).
10. **Provisioning:** creating a tenant runs `CREATE DATABASE` + role, migrations to head, then
    seeds the first admin. Offboarding runs export, then a retention period, then `DROP DATABASE`.

## Deployment: same-origin API, Host passed through (added in P0-2a)
- The browser calls the API **same-origin** on the tenant's host (relative `/api/...`), so the
  backend sees that host. By default there is no CORS at all. `CORS_ORIGINS` (P0-6) is an
  explicit opt-in: a comma-separated list of exact origins that are allowed with credentials.
  `*` and other wildcards are refused at startup. The list is global, so it applies to all
  tenants. Tenant resolution is unaffected, because a cross-origin call still goes to the
  tenant's own host and the tenant comes from that `Host`, never from `Origin`.
- Whatever sits in front of the backend must forward `/api` **with the original `Host`
  header**. Dev: the Nuxt dev server proxies `/api` (`nitro.devProxy`, `changeOrigin: false`).
  Production: nginx in front of the static SPA does the same, e.g.
  `location /api/ { proxy_pass http://backend:8000; proxy_set_header Host $host; }`
  (the frontend image has no such proxy yet; it is part of the hosting setup, P2-3).
- The backend reads **only** `Host` (lowercased, port and trailing dot stripped). It never
  reads `X-Forwarded-Host`/`Forwarded`, so a proxy that rewrites `Host` breaks tenant
  resolution instead of silently trusting a client header. The edge must reject or
  overwrite client-supplied `Host` values for hosts it doesn't serve.
- Hostname → tenant lookups are cached in process for 60 s (hits and misses), so a
  suspension or a new hostname takes effect within a minute. `/api/health` and the API
  docs are tenantless and work on any host; every other route depends on `get_tenant`
  (enforced by a route-enumeration test).
- Links in emails use the resolved tenant hostname with `BASE_URL`'s scheme and port.

## Tenant databases and credentials (added in P0-2b)
- **Control plane → database.** `tenants` has `db_name` and `db_role` (unique, plain
  lowercase identifiers enforced by a check constraint) and a nullable `db_host` (NULL = the
  default cluster, `TENANT_DB_HOST`/`TENANT_DB_PORT`). Setting `db_host` moves a tenant to
  another cluster; the registry notices the changed URL and replaces the engine (within the
  resolver's 60 s cache).
- **Credentials (deviation from §4's "secret store").** No password is stored anywhere per
  tenant. The `TenantCredentials` interface (`app/tenancy/credentials.py`) has one
  implementation: password = `HMAC-SHA256(TENANT_DB_MASTER_SECRET, tenant_id)`, hex. The app
  refuses to start if the master secret is missing or shorter than 32 bytes.
  Trade-off: one master secret unlocks every tenant DB (a leak of it is a leak of all
  tenants, though the attacker still needs network access to the cluster), and rotating it
  means re-setting every role's password (re-run provisioning) in step with the app's config.
  In exchange there is nothing per tenant to store, sync or back up. A real secret store
  (e.g. per-tenant passwords in Vault/KMS) can replace it behind the same interface without
  touching the control plane.
- **Engine registry** (`app/tenancy/registry.py`): the only place that creates engines for
  tenant data. Lazy per tenant, `pool_size=2, max_overflow=3, pool_pre_ping`, LRU-capped at
  `TENANT_DB_MAX_ENGINES` (default 50), evicted engines are disposed. Creation happens under a
  lock, so concurrent first requests share one engine. `get_db` depends on `get_tenant` and
  yields a session from that tenant's engine; there is no shared tenant engine. A guard test
  fails if code under `app/` outside `app/tenancy` (widened from `app/api` and `app/core` in
  P0-9) creates an engine or connection itself.
- **Roles.** Each tenant role is `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE`, owns its database
  and `public` schema (so migrations run as the tenant role), and `CONNECT`/`TEMPORARY` are
  revoked from `PUBLIC` on each tenant DB and on the cluster's non-tenant DBs (`postgres`,
  the admin DB, the control plane). A test asserts that A's role can connect to none of
  B's DB, the control plane, `postgres` or the admin DB. As DB owner the tenant role can
  create *trusted* extensions in migrations (`btree_gist`, P0-10, ADR 0005); untrusted ones
  would need a provisioning step as the admin. Note: the `pg_database` catalog is
  still readable by every role on the cluster, so a tenant role that can run SQL can list
  all database names (`tenant_<slug>`, i.e. customer names). Use opaque `db_name`s or a
  dedicated cluster if that matters for a customer.
- **Passwords never travel in SQL text.** Provisioning sends a client-computed
  SCRAM-SHA-256 verifier as the role's `PASSWORD`, so server statement/error logs (and
  pgaudit) can't capture the derived password.
- **Provisioning** (`app/tenancy/provisioning.py`, `python -m app.tenancy provision`):
  creates the role and DB with an admin connection (`TENANT_ADMIN_DATABASE_URL`, used only
  by provisioning, never by the app), then runs the tenant Alembic history as the tenant
  role. Idempotent; re-running re-sets the password.
- **Migrations.** `alembic -x tenant=<slug> …` targets one tenant DB (looked up in the
  control plane). `migrate --all`, the bare-`alembic` refusal and the CI loop came in P0-2c
  (below).
- **`instance_id` is gone** from tenant tables (migration `d2b0_drop_instance_id`, a contract
  step: pre-P0-2b app versions can't run against it). `instance_config` is now the tenant's
  single settings row (`id = 1`). P0-4 squashed the tenant history, `d2b0_drop_instance_id`
  included, into one baseline revision (`0001_tenant_baseline`, same schema); `migrate`
  restamps databases still at `d2b0_drop_instance_id`.

## Tenant lifecycle (added in P0-2c)
- **CLI** `python -m app.tenancy` (operators only; README → "Operating tenants"): `create`
  (register as `provisioning` → DB + role → migrate → settings row → first admin → `active`;
  resumable), `migrate --all | --tenant` (every status, one by one, per-tenant report,
  non-zero exit if any failed), `suspend`/`activate`, `export`, `drop`, plus the building
  blocks `register`/`provision` and dev-only `seed-demo`. Output: IDs, slugs, host and
  database names only. DB errors are printed as class, SQLSTATE and object names, never
  message text (both DETAIL and the primary message can contain row values).
- **Downgrades destroy data**, so `migrate` refuses any target below a tenant's current
  revision (`-N`, an ancestor, `base`) before touching any tenant, unless
  `--allow-downgrade`; `base` is refused outside `APP_ENV=development` even then.
  `migrate_tenant_database` has the same guard, so `provision --revision` can't downgrade.
- **Status `provisioning`** (control-plane migration c0a3): never resolved, so a half-created
  tenant is never served.
- **Bare `alembic`** (no `-x tenant`) refuses unless `APP_ENV=development` and an explicit
  `DATABASE_URL` (scratch DB for autogenerate). The shared `booking` dev DB is retired; dev
  compose provisions a `demo` tenant like any other.
- **Control plane access.** The app connects as `control_app` (c0a3): LOGIN, no other
  attributes, CONNECT + SELECT on `tenants`/`tenant_hostnames` only. It refuses to start if
  its role is privileged or can write either table. The migration refuses to adopt an
  existing privileged or tenant role as `CONTROL_APP_DB_ROLE`, and its downgrade drops the
  role only if the migration created it (role comment marker). The CLI and control-plane migrations use
  `CONTROL_ADMIN_DATABASE_URL`. New control-plane tables need an explicit grant to be read.
- **Clusters.** Admin URL per cluster: `TENANT_ADMIN_DATABASE_URL` (default cluster) and
  `TENANT_ADMIN_DATABASE_URLS` (`{db_host: url}`); `create --db-host` places a tenant.
- **Non-superuser admins** (managed clusters) need `CREATEDB CREATEROLE`. They grant
  themselves membership in each tenant role (PG16 only gives them ADMIN OPTION, which isn't
  enough to own or drop its database). REVOKEs they can't perform are tolerated, but
  provisioning then verifies with `has_database_privilege` that `PUBLIC` can't connect to
  the tenant DB and the tenant role can't connect to `postgres`, the admin DB or the control
  plane, and fails with the list of offenders otherwise. Any other non-superuser role
  (metrics, backups) needs an explicit `GRANT CONNECT`.
- **Export** (exit plan): one UTF-8 CSV per table, ordered by primary key, values rendered
  with pinned settings (UTC, ISO dates), plus `manifest.json` (tenant, revision, row counts,
  SHA-256 per file). One REPEATABLE READ snapshot, as the tenant role. Files are mode 0600.
- **Drop** needs `--confirm <slug>`, a `suspended` (or never-served `provisioning`) tenant
  and a verified export (or `--no-export-i-understand`). It freezes the DB (revokes the
  tenant role's CONNECT, ends its sessions with `pg_terminate_backend(pid, 5000)` and checks
  none are left, so no commit can land after the comparison's snapshot), re-hashes the live
  data and compares it with the manifest, and only then drops DB, role, hostnames and the
  tenant row. On any failure it restores CONNECT and stops.

## Alternatives considered
- *Shared schema + `instance_id` + Row-Level Security:* cheapest to run, but isolation depends
  on every query being correct. Rejected: the product owner wants physical separation, and it's
  a stronger argument in public-sector procurement.
- *Schema per tenant:* a middle ground, but it shares roles and catalogs, and per-tenant
  backup and restore is clumsier. Rejected.

## Consequences
- **+** Isolation is enforced by Postgres authentication, not query discipline. Per-tenant
  backup, restore, export and deletion are trivial. Noisy tenants can be moved.
- **−** Migration rollout across N databases needs tooling and monitoring. More connections
  are open overall. Cross-tenant reporting (vendor analytics) has to aggregate via jobs, never
  live joins.
- Tests need a control-plane DB plus at least two tenant DBs. The key negative test is
  "tenant A's token on tenant B's host → 401, and no query reaches tenant B's DB".
