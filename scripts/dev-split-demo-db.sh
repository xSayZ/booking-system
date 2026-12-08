#!/usr/bin/env bash
# One-time dev migration for P0-2b (ADR 0001): move the demo tenant's data out of the legacy
# shared dev database (`booking`, or LEGACY_DB) into its own database `tenant_demo` with its
# own role. `booking` is left untouched as a backup; the app no longer uses it (retired in
# P0-2c), so drop it once you've checked the demo tenant (the last line tells you how).
# Only for volumes from before P0-2b; run it before `docker compose up` (which then finds
# demo already created and seeded). Run from the repo root with the dev stack's db running.
#   - tenant_demo filled by this script (its completion marker is set) or at the retired
#     head d2b0_drop_instance_id (split by the pre-P0-4 version): done, nothing to do.
#   - tenant_demo exists without the marker (an earlier run failed half-way, or it was
#     created by `docker compose up`): stops and tells you to drop it and rerun. It never
#     copies into an existing database, and never drops one itself.
#   The copy is built completely (into a temp file) before anything is copied, and runs in
#   one transaction that also sets the marker (`COMMENT ON DATABASE`), so the marker exists
#   only if every row was copied. Row counts are compared with the legacy DB afterwards.
#
# Since P0-4 the tenant history is a single baseline (no revision with `instance_id` is left
# to provision at), so tenant_demo is created at head and the legacy rows are copied without
# their `instance_id` column. The legacy DB must be at `ccf1f1b872e5` (the last revision
# before P0-2b) and hold exactly one tenant, which is checked first.
set -euo pipefail

cd "$(dirname "$0")/.."
compose() { docker compose -f infra/docker-compose.dev.yml "$@"; }
dbq() { compose exec -T db sh -c "psql -U \"\$POSTGRES_USER\" -d $1 -tAc \"$2\""; }
LEGACY_DB="${LEGACY_DB:-booking}"
LEGACY_REVISION=ccf1f1b872e5
# Foreign-key order: parents first.
TABLES="instance_config locations users rooms resources bookable_windows bookings"
# Set on tenant_demo in the copy's own transaction: present only if the copy committed whole.
MARKER="split from the legacy dev DB by scripts/dev-split-demo-db.sh"
marker() { dbq postgres "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = 'tenant_demo'"; }
drop_and_rerun() {
  echo "Drop it and rerun:" >&2
  echo "  docker compose -f infra/docker-compose.dev.yml exec db sh -c 'dropdb -U \"\$POSTGRES_USER\" tenant_demo'" >&2
  exit 1
}

head=$(compose run --rm --no-deps tenant-bootstrap alembic heads 2>/dev/null | awk '/\(head\)/ {print $1}')
[ -n "$head" ] || { echo "could not determine the tenant schema head" >&2; exit 1; }

if [ "$(dbq postgres "SELECT 1 FROM pg_database WHERE datname = 'tenant_demo'")" = "1" ]; then
  current=$(dbq tenant_demo "SELECT version_num FROM alembic_version" 2>/dev/null || true)
  if [ "$current" = "d2b0_drop_instance_id" ]; then
    echo "tenant_demo was split out by the pre-P0-4 version of this script: nothing to do"
    echo "run 'python -m app.tenancy migrate --all' (tenant-bootstrap) to restamp it to $head"
    exit 0
  fi
  if [ "$current" = "$head" ] && [ "$(marker)" = "$MARKER" ]; then
    echo "tenant_demo is already split out (at $head): nothing to do"
    exit 0
  fi
  echo "tenant_demo exists (at '${current:-no version}') but this script didn't complete a copy" >&2
  echo "into it: a previous run failed half-way, or it was created by 'docker compose up'" >&2
  echo "(then it isn't the legacy data and you may not need this script at all)." >&2
  drop_and_rerun
fi

# 1. The legacy DB: the schema this script knows, and one tenant only. Dropping instance_id
#    would otherwise merge several tenants' rows (users of one could log in on the other).
legacy=$(dbq "$LEGACY_DB" "SELECT version_num FROM alembic_version" 2>/dev/null || true)
if [ "$legacy" != "$LEGACY_REVISION" ]; then
  echo "$LEGACY_DB is at '${legacy:-no version}', expected $LEGACY_REVISION: not a pre-P0-2b dev DB" >&2
  exit 1
fi
union=""
for t in $TABLES; do
  [ "$t" = bookable_windows ] && continue  # never had instance_id
  union="${union:+$union UNION ALL }SELECT instance_id FROM $t"
done
tenants=$(dbq "$LEGACY_DB" "SELECT count(DISTINCT instance_id) FROM ($union) AS t")
settings_rows=$(dbq "$LEGACY_DB" "SELECT count(*) FROM instance_config")
if [ "$tenants" -gt 1 ] || [ "$settings_rows" -gt 1 ]; then
  echo "$LEGACY_DB holds more than one tenant ($tenants instance_ids, $settings_rows settings rows): split them first" >&2
  exit 1
fi

# 2. Control plane to head: the demo tenant gets db_name/db_role = tenant_demo.
compose run --rm --no-deps tenant-bootstrap alembic -c alembic_control.ini upgrade head
# 3. Create the role + database, migrated to head (as the tenant's own role).
compose run --rm --no-deps tenant-bootstrap python -m app.tenancy provision --slug demo
# 4. Copy the rows: every column tenant_demo has, from the same-named legacy column (so
#    instance_id is left behind; instance_config.id takes its default 1). If anything below
#    fails, tenant_demo stays at head without the marker, and a rerun stops (see the top).
copy_sql=$(mktemp)
trap 'rm -f "$copy_sql"' EXIT
# 4a. Build the whole copy script first: a failing export stops here (set -e), before psql
#     has seen any of it. The marker is its last statement.
for t in $TABLES; do
  cols=$(dbq tenant_demo "SELECT string_agg(quote_ident(column_name), ',' ORDER BY ordinal_position) FROM information_schema.columns WHERE table_schema = 'public' AND table_name = '$t' AND NOT (table_name = 'instance_config' AND column_name = 'id')")
  [ -n "$cols" ] || { echo "tenant_demo has no table $t" >&2; exit 1; }
  echo "COPY public.$t ($cols) FROM stdin;" >> "$copy_sql"
  compose exec -T db sh -c "psql -v ON_ERROR_STOP=1 -U \"\$POSTGRES_USER\" -d $LEGACY_DB -c \"COPY (SELECT $cols FROM public.$t) TO STDOUT\"" >> "$copy_sql"
  echo '\.' >> "$copy_sql"
done
# Same transaction: every table must have as many rows as the legacy DB (else it aborts),
# and only then is the marker set.
for t in $TABLES; do
  want=$(dbq "$LEGACY_DB" "SELECT count(*) FROM public.$t")
  echo "DO \$\$ BEGIN IF (SELECT count(*) FROM public.$t) <> $want THEN RAISE EXCEPTION 'row count mismatch in $t (expected $want)'; END IF; END \$\$;" >> "$copy_sql"
done
echo "COMMENT ON DATABASE tenant_demo IS '$MARKER';" >> "$copy_sql"
# 4b. Run it in one transaction. A truncated feed could commit a partial copy, but never the
#     count checks and marker after it: checked right below (and by any rerun).
compose exec -T db sh -c 'psql --single-transaction -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" -d tenant_demo' < "$copy_sql"
if [ "$(marker)" != "$MARKER" ]; then
  echo "the copy into tenant_demo did not complete (no completion marker)." >&2
  drop_and_rerun
fi
# 5. Restart the backend so it starts with the tenant DB settings.
compose up -d backend
echo "demo tenant now lives in tenant_demo"
echo "once you've checked it, drop the retired shared DB:"
echo "  docker compose -f infra/docker-compose.dev.yml exec db sh -c 'dropdb -U \"\$POSTGRES_USER\" $LEGACY_DB'"
