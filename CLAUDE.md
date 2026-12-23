# CLAUDE.md

Multi-tenant SaaS for booking **staff resources** (rooms, simulation labs, equipment and
training sessions) in **Nordic public healthcare**. Customers are regions and municipalities.
Each customer is a tenant with **its own PostgreSQL database** (ADR 0001). A
control-plane DB maps hostnames to tenant databases. The product holds **no patient data**: keep it
that way, since adding any would change the compliance class (see `docs/COMPLIANCE.md`).

Working product name: TBD. Don't hardcode any customer's name or branding (the original
pilot was built for one region; that branding is legacy and is being moved into tenant themes).

## Team: how work gets done
This repo uses three subagents (`.claude/agents/`) coordinated by the main session as **lead**:

| Role | Does | Doesn't |
|---|---|---|
| `designer` | UX specs, design tokens and white-label theming, copy (sv/en), WCAG 2.1 AA audits | touch API calls, stores or backend |
| `programmer` | one roadmap item at a time: code, migrations, tests | make visual design decisions without a spec |
| `reviewer` | read-only review: tenant isolation, auth, correctness, GDPR, migrations, tests, a11y | edit code |

Flow: `/deliver <roadmap-id>` (`.claude/skills/deliver/SKILL.md`). The flow is design spec (if UI) → implement →
review (+ a11y audit for UI) → fix loop (max 3 rounds) → user. Nothing is called done without
a reviewer APPROVE and passing checks. The backlog lives in `docs/ROADMAP.md`.

## Architecture
- `backend/`: FastAPI, async SQLAlchemy 2 (asyncpg), Alembic, Redis (locks, magic-link tokens),
  Celery (planned, for email and reminders). Routers in `app/api/`, domain logic in `app/core/`
  (`booking_engine.py` and `availability.py` hold the booking rules), models in `app/models/`.
- `frontend/`: Nuxt 4 SPA (`ssr: false`), Pinia, Tailwind, @nuxtjs/i18n (sv default, en),
  FullCalendar. API access goes through `app/composables/useApi.ts`.
- `infra/`: docker compose for dev (Postgres 16, Redis 7, Mailhog).
- `docs/adr/`: architecture decisions. Read the relevant ADR before changing tenancy or auth.

### Booking domain
A **location** has **rooms** and **resources** (pooled or individual equipment). Bookable
**windows** define the allowed slots per entity (weekday, validity range, blackout dates). A
booking must exactly match a window. Conflicts are prevented by a Redis lock plus an overlap
check. Admins review bookings (`admin_status`: pending_review, acknowledged or flagged).

## Hard rules
1. Tenant = the database. It's resolved from the host, never from request input. Sessions come only
   from tenant-aware `get_db`, tokens are bound to the tenant, and Redis keys and jobs carry the
   tenant ID (ADR 0001). Each tenant DB has its own role; engines come only from the registry
   (`app/tenancy/registry.py`). There is no `instance_id`: never add a tenant column to tenant tables.
2. Every endpoint has an explicit role requirement (ADR 0002).
3. No personal data in logs. Datetimes are UTC and tz-aware.
4. Migrations are reversible, including enum types, and come with every model change.
5. Every UI string goes in i18n, Swedish first. WCAG 2.1 AA.
6. Fixing a known bug means turning its `xfail(strict=True)` test into a passing test.

## Commands
```bash
# Dev stack: open http://demo.localhost:3000 (tenant = Host header; plain localhost → API 404s)
cp infra/.env.example infra/.env && docker compose -f infra/docker-compose.dev.yml up
# once per fresh volume: register the demo tenant, then create its DB + role (tenant_demo)
# and migrate it. The app connects as that role (password derived from TENANT_DB_MASTER_SECRET;
# compose has a dev default). Seed data goes into tenant_demo, not the `booking` DB.
docker compose -f infra/docker-compose.dev.yml exec backend \
  python -m app.tenancy register --slug demo --host demo.localhost --tenant-id <uuid>
docker compose -f infra/docker-compose.dev.yml exec backend python -m app.tenancy provision --slug demo
# migrate one tenant DB: alembic -x tenant=<slug> upgrade head  (bare `alembic` = `booking` DB)
# volume from before P0-2b (demo data in `booking`): scripts/dev-split-demo-db.sh, once

# Backend checks (same as CI)
cd backend
pip install -r requirements.txt -r requirements-dev.txt
ruff check . && ruff format --check .
pytest                                   # unit only
# + integration. TEST_DATABASE_URL must be a superuser: the tests provision tenant_a_test and
# tenant_b_test (own DB + role each) through it, and drop them afterwards.
TEST_DATABASE_URL=postgresql+asyncpg://test:test@localhost:55432/test \
TEST_CONTROL_DATABASE_URL=postgresql+asyncpg://test:test@localhost:55432/control_test pytest
alembic upgrade head && alembic check    # tenant schema matches models (DATABASE_URL)
alembic -c alembic_control.ini upgrade head && alembic -c alembic_control.ini check  # control plane

# Frontend checks (same as CI)
cd frontend && npm ci && npx nuxi typecheck && npm run generate
```
**No local Python?** `scripts/ci-backend.sh` runs every backend CI step (lint, format, tests
incl. integration, migrations, audit) in Docker with a throwaway Postgres. Extra args go to
pytest, e.g. `scripts/ci-backend.sh -k admin`. Frontend in Docker:
`docker run --rm -v "$(pwd -W)/frontend:/src:ro" node:22-alpine sh -c 'cp -r /src /w && cd /w && npm ci && npx nuxi typecheck && npm run generate'`
(Git Bash: prefix with `MSYS_NO_PATHCONV=1`).

Throwaway test DB: `docker run -d --rm --name booking-testdb -e POSTGRES_USER=test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=test -p 55432:5432 postgres:16-alpine`,
then `docker exec booking-testdb createdb -U test control_test` for the control plane.

## Git & CI
- Branch per roadmap item (`sec/P0-1-admin-roles`). Use Conventional Commits that mention the item ID.
- PRs into `main` need green CI (`.github/workflows/ci.yml`) and one approving human review.
- `main` builds images to GHCR and deploys to **staging** automatically. **Production** deploys
  happen only from a version tag, through a GitHub Environment with required reviewers.
