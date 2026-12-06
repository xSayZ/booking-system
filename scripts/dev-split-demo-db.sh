#!/usr/bin/env bash
# One-time dev migration for P0-2b (ADR 0001): move the demo tenant's data out of the shared
# dev database (`booking`, POSTGRES_DB) into its own database `tenant_demo` with its own role.
# `booking` is left untouched (it's the bare-`alembic` default DB now, and a backup).
# Run from the repo root with the dev stack's db running.
#   - tenant_demo at the tenant schema head: done, nothing to do.
#   - tenant_demo exists but isn't at head (an earlier run failed half-way): stops and tells
#     you to drop it and rerun. It never copies into a half-filled database.
set -euo pipefail

cd "$(dirname "$0")/.."
compose() { docker compose -f infra/docker-compose.dev.yml "$@"; }
dbq() { compose exec -T db sh -c "psql -U \"\$POSTGRES_USER\" -d $1 -tAc \"$2\""; }

head=$(compose run --rm --no-deps backend alembic heads 2>/dev/null | awk '/\(head\)/ {print $1}')
[ -n "$head" ] || { echo "could not determine the tenant schema head" >&2; exit 1; }

if [ "$(dbq '"$POSTGRES_DB"' "SELECT 1 FROM pg_database WHERE datname = 'tenant_demo'")" = "1" ]; then
  current=$(dbq tenant_demo "SELECT version_num FROM alembic_version" 2>/dev/null || true)
  if [ "$current" = "$head" ]; then
    echo "tenant_demo is already at $head: nothing to do"
    exit 0
  fi
  echo "tenant_demo exists but is at '${current:-no version}', not $head: a previous run" >&2
  echo "failed half-way. Drop it and rerun:" >&2
  echo "  docker compose -f infra/docker-compose.dev.yml exec db sh -c 'dropdb -U \"\$POSTGRES_USER\" tenant_demo'" >&2
  exit 1
fi

# 1. Control plane to head: the demo tenant gets db_name/db_role = tenant_demo.
compose run --rm --no-deps backend alembic -c alembic_control.ini upgrade head
# 2. Create the role + database, migrated to the last schema that still has instance_id.
compose run --rm --no-deps backend python -m app.tenancy provision --slug demo --revision ccf1f1b872e5
# 3. Copy the rows (everything in `booking` is the demo tenant's) in one transaction.
compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --data-only --disable-triggers --exclude-table=alembic_version | psql --single-transaction -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" -d tenant_demo'
# 4. Run the rest of the tenant history (drops instance_id; refuses mixed tenants) as the
#    tenant's own role.
compose run --rm --no-deps backend alembic -x tenant=demo upgrade head
# 5. Restart the backend so it starts with the tenant DB settings.
compose up -d backend
echo "demo tenant now lives in tenant_demo"
