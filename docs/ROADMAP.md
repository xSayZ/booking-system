# Roadmap

Suggested Phase 0 order: **P0-1 → P0-3 → P0-6 → P0-4 → P0-2a → P0-2b → P0-2c**, then
the rest. Upgrading dependencies and settings first, and squashing migrations into one baseline,
makes the database-per-tenant split much easier.

Each item is one `/deliver <id>` run (one branch, one PR). Roles: **P** programmer,
**D** designer, **R** reviewer (always). Tick items when merged. Order within a phase is the
suggested order.

## Phase 0: Make it safe (blocks any customer pilot)

| ID | Item | Roles | Acceptance |
|---|---|---|---|
| ~~P0-1~~ ✅ | **Role-based authorization.** Add `require_role("admin")` (ADR 0002) to every `/api/admin/*` route and to `cancel_booking`'s admin path (currently `is_admin = False  # TODO`). | P | `test_non_admin_cannot_*` pass (xfail removed); every route in OpenAPI has a declared role. |
| ~~P0-2a~~ ✅ | **Control plane + tenant resolution** (ADR 0001 §1–2). Separate control-plane DB with its own Alembic history (`tenants`: id, slug, hostnames, DSN secret ref, status). Middleware resolves the tenant from the Host header, so unknown hosts → 404. Tokens get a `tid` claim that must match the host. Redis keys get the `t:<id>:` prefix. The API stops accepting `instance_id` in requests. Also covers: admin cancel/modify must be limited to the admin's own tenant (since P0-1, an admin can act on another tenant's booking by UUID), and remove `email` from the JWT payload. | P | Tests: unknown host → 404; tenant A's token on tenant B's host → 401; magic link issued on A can't be redeemed on B. |
| ~~P0-2b~~ ✅ | **Per-tenant databases** (ADR 0001 §3–6, 9). Engine registry (lazy, LRU-capped, small pools). `get_db` yields the resolved tenant's session and fails without one. Own DB role per tenant. Drop the now-redundant `instance_id` columns. Test fixtures: control plane + 2 tenant DBs. | P | `test_users_only_see_their_own_tenants_locations` is rewritten for two databases and passes. A request on tenant A provably never opens a connection to B's DB (test asserts on the engine registry). Cross-tenant negative tests also cover `delete_resources_bulk` and `restore_resource` (cross-tenant writes found in the P0-2a review). |
| ~~P0-2c~~ ✅ | **Tenant lifecycle tooling** (ADR 0001 §7, 10). `python -m app.tenancy` CLI: `create` (DB + role + migrate + first admin), `migrate --all` (non-zero exit if any tenant fails, per-tenant report), `export`, `drop`. CI runs `migrate --all` over 2 tenant DBs, round-trip included. The dev compose file provisions a `demo` tenant. Also (from P0-2b): a bare `alembic upgrade` without `-x tenant` refuses outside dev; provisioning works for tenants whose `db_host` is a different cluster, and on managed clusters with a non-superuser admin it verifies the `REVOKE CONNECT` actually took effect (`has_database_privilege`), failing loudly otherwise; document that other non-superuser roles (metrics or backup agents) need an explicit `GRANT CONNECT`; the app's control-plane connection uses a non-superuser role; the legacy shared `booking` dev DB is retired. | P | CI job green. README documents onboarding and offboarding a customer. |
| ~~P0-3~~ ✅ | **Dependency security.** Upgrade FastAPI/Starlette, jinja2 and aiosmtplib. Replace `python-jose` (its `ecdsa` dependency has an unfixed CVE) with `PyJWT`. Run `npm audit fix` (55 vulns, 6 critical). | P | `pip-audit` and `npm audit --audit-level=high` are clean. Remove `continue-on-error` from both CI steps. |
| P0-4 | **Reversible migrations.** Downgrades leave enum types behind, so downgrade → upgrade fails. There is no prod data yet: squash into one baseline migration with a correct `downgrade()`. | P | CI "migration round-trip" step passes. Remove its `continue-on-error`. |
| P0-5 | **Availability colouring bug.** `_day_status` compares naive slots with tz-aware DB times, so booked days never show red/yellow. Also use the location's timezone when building slot datetimes. | P | `test_tz_aware_bookings_from_db_are_counted` passes, plus a DST-boundary test. |
| P0-6 | **Secrets & config.** Use one `pydantic-settings` `Settings` object. Refuse to start if `SECRET_KEY` is the default or short. Turn off SQL `echo=True` (it logs personal data). Read CORS origins from config. Enable SMTP STARTTLS. Also (from P0-3): `app/core/email.py` `send_email` prints the recipient and the full HTML (including the magic-link token) to stdout when SMTP isn't configured, so stop that; require a `SECRET_KEY` of at least 32 bytes (PyJWT warns on short HMAC keys). | P | The app refuses to boot in `ENV=production` with weak secrets. Test covers it. |
| P0-7 | **Session hardening.** Shorten the JWT lifetime (≤ 8h) and add refresh, *or* move to an httpOnly cookie session. Rate-limit `/api/auth/magic-link` per IP and per email (Redis). Also (from P0-3): `decode_access_token` should require `exp`, `tid` and `user_id` (`options={"require": [...]}`). | P | ADR 0003 records the decision. Rate-limit test. |
| P0-8 | **Frontend typecheck green.** Type `dashboard.vue` refs (`never[]` errors) and remove the hardcoded stats ("84%", "6 veckor", fixed date). Also (from P0-3): the CI typecheck step relies on `npm i --no-save vue-tsc typescript`, so add them as devDependencies; fix the dashboard `NuxtLink`s to non-existent routes (NUXT_B4025) and the `css.devSourcemap` deprecation; the remaining errors are in `admin/rooms.vue` and `auth/register.vue`. | P, D | `nuxi typecheck` passes. Remove `continue-on-error` from the CI step. |
| P0-9 | **Broken infra.** The compose `worker` service points to a missing `app.workers`. Add a minimal Celery app (confirmation/cancellation email tasks) or remove the service. The password-login UI has no backend, so remove it until P1-4. The dev compose `frontend` runs `nuxt dev` without `--host 0.0.0.0`, so it's unreachable from the host. When Celery workers arrive, widen the tenant-engine AST guard from `app/api` and `app/core` to all of `app/` (allowlisting `app/tenancy`), and pass `tenant_id` explicitly in every task. Send magic-link emails via Celery (enqueue, then return) to close the existing-vs-unknown email timing difference. Wire up the admin emails left as TODOs: `send_email` on admin cancel (currently ignored) and a confirmation on acknowledge. | P | `docker compose up` starts every service without crash loops. |
| P0-10 | **DB-level double-booking guard.** Add a Postgres exclusion constraint (`btree_gist`, `tstzrange` overlap per entity where status is confirmed) as a backstop to the Redis lock. Also: `admin_modify_booking` doesn't update `booking.location_id` when the entity moves to another location (found in P0-2a review). | P | Concurrency test: 20 parallel requests for one slot produce exactly 1 booking. |

## Phase 1: Multi-tenant SaaS core

| ID | Item | Roles |
|---|---|---|
| P1-1 | **White-label theming.** Semantic design tokens as CSS variables per tenant (`--bg-canvas`, `--bg-surface`, `--text-*`, `--brand-primary*`, `--status-available/limited/booked`, …) plus logo and product name, following `docs/design/aesthetics.md`: new sans-serif type, tabular numerals, contrast-checked tenant themes, and removal of emoji, streaks and the placeholder photo slot. Remove `rjl-*` classes and "Metodikum"/RJL copy. | D → P |
| P1-2 | **Tenant onboarding UI.** Vendor console (control plane) on top of the P0-2c CLI: create or suspend a tenant, set hostname, first admin and allowed email domains (`registration_mode` already exists), and view per-tenant migration version. Include control-plane metadata (hostnames, settings) in the tenant export (from P0-2c). | D → P |
| P1-3 | **Admin console.** CRUD for locations, rooms, resources and bookable windows (backend exists, UI only has rooms). Validate referenced `location_id`/`entity_id` exist, so creates return 404/422 instead of 500 on an FK violation. | D → P |
| P1-4 | **Auth options.** Magic link (exists), optional password + TOTP. Plan for **SITHS eID / Freja / SAML-OIDC SSO** to the region IdP, which is a procurement requirement for most regions. | P |
| P1-5 | **Audit log.** Append-only log of admin actions and booking changes (who, what, when, tenant). Acknowledge, flag and modify don't record which admin acted yet. Admins can view it. | P → D |
| P1-6 | **Booking flow v2.** Calendar → slot → confirm, under 30 s on mobile. Notification emails (confirmation, cancellation, reminder) via Celery, localised. | D → P |
| P1-7 | **Accessibility pass + statement.** WCAG 2.1 AA audit of every page and a published *tillgänglighetsredogörelse*. | D → P |

## Phase 2: Operate it as a business

| ID | Item | Roles |
|---|---|---|
| P2-1 | **GDPR tooling.** Export and erase a user's data, configurable retention (auto-anonymise old bookings), records of processing. | P |
| P2-2 | **Observability.** Structured JSON logs (no personal data), request IDs, Sentry/GlitchTip (EU-hosted), uptime checks, `/api/health` deep check (DB + Redis). | P |
| P2-3 | **Production deploy.** EU/Swedish hosting, managed Postgres with PITR backups and a tested restore, Redis ≥ 6.2 (`GETDEL`), edge rate limiting on unknown hosts, nginx `/api` proxy preserving `Host`, prod Dockerfiles, migrations as a release step (`python -m app.tenancy migrate --all`; the control-plane job needs `CONTROL_ADMIN_DATABASE_URL` and `CONTROL_APP_DB_PASSWORD`, the app only the read-only `control_app` URL; replace the `cd.yml` placeholder). From P0-2c: a per-tenant DB port for dedicated clusters (only `db_host` exists today), and verify provisioning against the chosen managed Postgres provider. | P |
| P2-4 | **Usage reporting.** Utilisation per room/resource, no-show rate (`attendance_required` exists), CSV export for the customer. | D → P |
| P2-5 | **Billing & plans.** Per-tenant plan limits, invoicing (public sector pays by invoice, so no card checkout). | P |
| P2-6 | **Integrations.** iCal feed / Outlook (Microsoft 365) calendar sync, room-display tablets (`display_token` exists). | P |
| P2-7 | **Dependency hygiene** (from P0-3). Remove the `tar` npm override in `frontend/package.json` once `@mapbox/node-pre-gyp`/`@vercel/nft` accept tar 8 (it is outside node-pre-gyp's declared `^7`). Clear the 13 moderate npm advisories (`glob`/`minimatch` via `replace-in-file`, `readdir-glob`/archiver). Consider a full `npm audit` gate without `--omit=dev`. | P |

## Open product questions
- Should admins be able to open any booking's detail (`GET /api/bookings/{id}` is owner-only
  today) or only see bookings through the admin queue? (raised in P0-1 review)
- Location-scoped admins via `accessible_location_ids` (ADR 0002 "later"): needed for the pilot?
