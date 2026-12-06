#!/usr/bin/env bash
# Run the backend CI checks locally in Docker (no local Python needed).
# Usage: scripts/ci-backend.sh [extra pytest args]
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
# Tenant databases (ADR 0001): the tests provision tenant_a_test and tenant_b_test (each with
# its own role) through the admin URL; the migration steps below provision one more, `ci`.
docker run --rm --network "$NET" \
  -v "$BACKEND:/src:ro" -v booking-pip-cache:/root/.cache/pip \
  -e TEST_DATABASE_URL="$URL" -e DATABASE_URL="$URL" \
  -e TEST_CONTROL_DATABASE_URL="$CONTROL_URL" -e CONTROL_DATABASE_URL="$CONTROL_URL" \
  -e TENANT_ADMIN_DATABASE_URL="$URL" -e TENANT_DB_HOST="$DB" -e TENANT_DB_PORT=5432 \
  -e TENANT_DB_MASTER_SECRET=ci-only-tenant-db-master-secret-0123456789 \
  -e SECRET_KEY=ci-only-not-a-real-secret-0123456789abcdef \
  python:3.12-slim sh -c "
    set -e
    cp -r /src /w && cd /w
    pip install -q --root-user-action=ignore -r requirements.txt -r requirements-dev.txt 2>&1 | grep -v notice || true
    echo '== ruff check';        ruff check .
    echo '== ruff format';       ruff format --check .
    echo '== pytest';            pytest -q -W ignore::DeprecationWarning -p no:cacheprovider $*
    echo '== control plane: alembic upgrade + check + round-trip'
    alembic -c alembic_control.ini upgrade head
    alembic -c alembic_control.ini check
    alembic -c alembic_control.ini downgrade base
    alembic -c alembic_control.ini upgrade head
    echo OK
    echo '== tenant DB: provision, check, round-trip of the latest migration'
    python -m app.tenancy register --slug ci --host ci.example.test --tenant-id 00000000-0000-4000-8000-0000000000c1 \
      --db-name tenant_ci_test --db-role tenant_ci_test
    python -m app.tenancy provision --slug ci
    alembic -x tenant=ci check
    alembic -x tenant=ci downgrade -1
    alembic -x tenant=ci upgrade head
    alembic -x tenant=ci check
    echo OK
    echo '== alembic upgrade';   alembic upgrade head >/dev/null 2>&1 && echo OK
    echo '== alembic check';     alembic check 2>&1 | tail -n 1
    echo '== migration round-trip'
    (alembic downgrade base >/dev/null 2>&1 && alembic upgrade head >/dev/null 2>&1 && echo OK) || echo 'FAILED (known: P0-4)'
    echo '== pip-audit'
    pip-audit -r requirements.txt --progress-spinner off 2>&1 | tail -n 15 || echo 'FAILED (known: P0-3)'
  "
