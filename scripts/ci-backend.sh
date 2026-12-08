#!/usr/bin/env bash
# Run the backend CI checks locally in Docker (no local Python needed).
# Usage: scripts/ci-backend.sh [extra pytest args], e.g. -k "admin or tenancy"
# (passed to the container's shell as positional parameters, so quoting survives).
# Mirrors .github/workflows/ci.yml → backend job. Cleans up after itself.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$ROOT/backend"
# Git Bash on Windows: docker needs a Windows path and no MSYS path rewriting.
if command -v cygpath >/dev/null 2>&1; then BACKEND="$(cygpath -w "$BACKEND")"; export MSYS_NO_PATHCONV=1; fi

NET="booking-ci-$$"
DB="booking-ci-db-$$"
cleanup() { docker rm -f "$DB" >/dev/null 2>&1 || true; docker network rm "$NET" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker network create "$NET" >/dev/null
docker run -d --name "$DB" --network "$NET" \
  -e POSTGRES_USER=test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=test postgres:16-alpine >/dev/null
for _ in $(seq 1 30); do docker exec "$DB" pg_isready -U test -d test >/dev/null 2>&1 && break; sleep 1; done
sleep 1
# Second database on the same server: the control plane (ADR 0001).
docker exec "$DB" createdb -U test control_test

URL="postgresql+asyncpg://test:test@$DB:5432/test"
CONTROL_URL="postgresql+asyncpg://test:test@$DB:5432/control_test"
# The app's read-only control-plane role (created by the control-plane migrations).
CONTROL_APP_PASSWORD="ci-only-control-app-password"
CONTROL_APP_URL="postgresql+asyncpg://control_app:$CONTROL_APP_PASSWORD@$DB:5432/control_test"
# Tenant databases (ADR 0001): the tests provision their own (tenant_*_test) through the
# admin URL; the lifecycle steps below create two more with the CLI and migrate them all.
docker run --rm --network "$NET" \
  -v "$BACKEND:/src:ro" -v booking-pip-cache:/root/.cache/pip \
  -e TEST_DATABASE_URL="$URL" -e SCRATCH_DATABASE_URL="$URL" \
  -e TEST_CONTROL_DATABASE_URL="$CONTROL_URL" -e CONTROL_ADMIN_DATABASE_URL="$CONTROL_URL" \
  -e CONTROL_DATABASE_URL="$CONTROL_APP_URL" -e CONTROL_APP_DB_PASSWORD="$CONTROL_APP_PASSWORD" \
  -e TENANT_ADMIN_DATABASE_URL="$URL" -e TENANT_DB_HOST="$DB" -e TENANT_DB_PORT=5432 \
  -e TENANT_DB_MASTER_SECRET=ci-only-tenant-db-master-secret-0123456789 \
  -e SECRET_KEY=ci-only-not-a-real-secret-0123456789abcdef \
  python:3.12-slim sh -c "
    set -e
    cp -r /src /w && cd /w
    pip install -q --root-user-action=ignore -r requirements.txt -r requirements-dev.txt 2>&1 | grep -v notice || true
    echo '== ruff check';        ruff check .
    echo '== ruff format';       ruff format --check .
    echo '== pytest';            pytest -q -W ignore::DeprecationWarning -p no:cacheprovider \"\$@\"
    echo '== control plane: alembic upgrade + check + round-trip'
    alembic -c alembic_control.ini upgrade head
    alembic -c alembic_control.ini check
    alembic -c alembic_control.ini downgrade base
    alembic -c alembic_control.ini upgrade head
    echo OK
    echo '== tenants: create 2 via the CLI, migrate --all, round-trip (base: development only), check each'
    python -m app.tenancy create --slug ci-one --name 'CI One' --host ci-one.example.test --admin-email admin@example.org
    python -m app.tenancy create --slug ci-two --name 'CI Two' --host ci-two.example.test --admin-email admin@example.org
    python -m app.tenancy migrate --all
    if python -m app.tenancy migrate --all --revision base --allow-downgrade >/dev/null 2>&1; then echo 'FAILED: migrating to base was allowed outside development'; exit 1; fi
    APP_ENV=development python -m app.tenancy migrate --all --revision base --allow-downgrade
    python -m app.tenancy migrate --all
    for slug in ci-one ci-two; do alembic -x tenant=\$slug check; done
    echo OK
    echo '== offboard one tenant via the CLI: suspend, export, drop'
    python -m app.tenancy suspend --slug ci-two
    python -m app.tenancy export --slug ci-two --out /tmp/ci-two-export
    python -m app.tenancy drop --slug ci-two --confirm ci-two --export-manifest /tmp/ci-two-export/manifest.json
    python -m app.tenancy migrate --all
    echo OK
    echo '== bare alembic refuses outside development'
    if alembic upgrade head >/dev/null 2>&1; then echo 'FAILED: a bare alembic run was allowed'; exit 1; fi
    echo OK
    echo '== scratch DB (APP_ENV=development): upgrade, check, round-trip from base'
    export APP_ENV=development DATABASE_URL=\$SCRATCH_DATABASE_URL
    alembic upgrade head >/dev/null 2>&1
    alembic check >/tmp/check.log 2>&1 || { cat /tmp/check.log; echo 'FAILED: alembic check'; exit 1; }; tail -n 1 /tmp/check.log
    alembic downgrade base >/dev/null 2>&1 || { echo 'FAILED: alembic downgrade base'; exit 1; }
    alembic upgrade head >/dev/null 2>&1 || { echo 'FAILED: alembic upgrade head after downgrade base'; exit 1; }
    alembic check >/tmp/check.log 2>&1 || { cat /tmp/check.log; echo 'FAILED: alembic check after the round-trip'; exit 1; }; tail -n 1 /tmp/check.log
    echo OK
    echo '== pip-audit'
    pip-audit -r requirements.txt --progress-spinner off
  " sh "$@"
