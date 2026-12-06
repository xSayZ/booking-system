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
3. **Sessions come from the tenant.** `get_db` yields a session from the tenant's engine. No code
   path can obtain a session without a resolved tenant. Requests without a tenant (health,
   control-plane admin) use separate dependencies.
4. **Each tenant has its own DB role**, with `CONNECT` only on its own database. Credentials
   are stored in the secret store, referenced from the control plane, and not kept in the
   control-plane table in plaintext. A bug in tenant routing then fails on authentication
   instead of reading the wrong tenant's data.
5. **Placement:** all tenant databases start on one managed EU cluster. The control plane
   stores a DSN per tenant, so a customer can be moved to a dedicated cluster (premium /
   data-residency requirement) without code changes.
6. **Connection pooling:** small per-tenant pools (e.g. size 2, overflow 3) with an LRU cap on
   open engines, plus PgBouncer (transaction mode) in front of the cluster before ~50 tenants.
7. **Migrations:** one Alembic history, applied to every tenant DB by a runner
   (`python -m app.tenancy.migrate --all`). The release step fails if any tenant fails. Tenants
   are briefly on different versions during a rollout, so migrations must be
   **expand/contract** (backwards compatible with the previous app version). The control plane
   has its own separate Alembic history.
8. **Background jobs** (Celery) carry `tenant_id` explicitly in every task payload.
9. **`instance_id` columns become redundant** inside tenant databases and get dropped in P0-2
   (the API stops accepting them right away).
10. **Provisioning:** creating a tenant runs `CREATE DATABASE` + role, migrations to head, then
    seeds the first admin. Offboarding runs export, then a retention period, then `DROP DATABASE`.

## Deployment: same-origin API, Host passed through (added in P0-2a)
- The browser calls the API **same-origin** on the tenant's host (relative `/api/...`), so the
  backend sees that host. There is no CORS configuration.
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
