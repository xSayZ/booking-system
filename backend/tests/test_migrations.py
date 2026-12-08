"""P0-4: the tenant schema history is one reversible baseline (hard rule 4).

`test_tenant_schema_round_trip_leaves_nothing_behind` guards every future tenant migration
as well: it runs all downgrades from head to base on a scratch tenant database, fails if any
table, sequence, index, view, function or enum/domain type survives, then upgrades again and
compares the result with the models (what `alembic check` does).
"""

import uuid

import psycopg2
import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401  (registers every model on Base.metadata)
from app.core.database import Base
from app.tenancy import lifecycle
from app.tenancy.credentials import TenantDatabase
from app.tenancy.provisioning import (
    BACKEND_DIR,
    RETIRED_TENANT_HEAD,
    RETIRED_TENANT_REVISIONS,
    TENANT_BASELINE,
    ProvisioningError,
    _alembic_config,
    _reaches_base,
    lookup_tenant_database,
    migrate_tenant_database,
)
from tests.conftest import TEST_CONTROL_DATABASE_URL, drop_tenant_dbs

integration = pytest.mark.integration


def _script() -> ScriptDirectory:
    return ScriptDirectory(str(BACKEND_DIR / "alembic"))


# --------------------------------------------------------------------------- unit


def test_tenant_history_is_one_line_from_the_baseline():
    script = _script()
    assert list(script.get_bases()) == [TENANT_BASELINE]
    assert len(script.get_heads()) == 1
    known = {rev.revision for rev in script.walk_revisions()}
    assert not known & set(RETIRED_TENANT_REVISIONS), "a retired revision ID was reused"


def test_only_the_retired_head_is_restamped():
    assert RETIRED_TENANT_REVISIONS[RETIRED_TENANT_HEAD] == TENANT_BASELINE
    older = {rev: to for rev, to in RETIRED_TENANT_REVISIONS.items() if rev != RETIRED_TENANT_HEAD}
    assert len(older) == 10 and set(older.values()) == {None}


def test_reaches_base_resolves_relative_targets():
    cfg = _alembic_config(make_url("postgresql://u@localhost/db"))
    head = _script().get_current_head()
    depth = len(list(_script().iterate_revisions(head, "base")))
    assert _reaches_base(cfg, head, "base")
    assert _reaches_base(cfg, head, f"-{depth}")
    assert _reaches_base(cfg, head, f"-{depth + 5}")
    assert not _reaches_base(cfg, head, f"-{depth - 1}")
    assert not _reaches_base(cfg, head, "head")
    assert not _reaches_base(cfg, head, TENANT_BASELINE)
    assert not _reaches_base(cfg, None, "-1")  # an empty database has nothing to drop


# --------------------------------------------------------------------------- integration

# Everything a migration could leave behind in `public`, except Alembic's own table.
_LEFTOVERS = """
SELECT c.relkind::text AS kind, c.relname::text AS name
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relname NOT IN ('alembic_version', 'alembic_version_pkc')
UNION ALL
SELECT 'type:' || t.typtype::text, t.typname::text
FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
WHERE n.nspname = 'public' AND t.typtype IN ('e', 'd', 'r', 'm')
UNION ALL
SELECT 'function', p.proname::text
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public'
ORDER BY 1, 2
"""


def _leftovers(engine) -> list[tuple[str, str]]:
    with engine.connect() as conn:
        return [tuple(row) for row in conn.execute(text(_LEFTOVERS))]


def _drift(engine) -> list:
    with engine.connect() as conn:
        return compare_metadata(MigrationContext.configure(conn), Base.metadata)


def _version(url: URL) -> list[tuple]:
    with create_engine(url, poolclass=NullPool).connect() as conn:
        return [tuple(row) for row in conn.execute(text("SELECT version_num FROM alembic_version"))]


def _set_version(url: URL, revision: str) -> None:
    conn = psycopg2.connect(
        host=url.host, port=url.port, user=url.username, password=url.password, dbname=url.database
    )
    try:
        with conn, conn.cursor() as cur:
            cur.execute("UPDATE alembic_version SET version_num = %s", (revision,))
    finally:
        conn.close()


@integration
def test_tenant_schema_round_trip_leaves_nothing_behind(_databases):
    name = "tenant_roundtrip_test"
    db = TenantDatabase(tenant_id=uuid.uuid4(), db_name=name, db_role=name)
    drop_tenant_dbs((name,))
    try:
        _databases.provision(db)
        url = _databases.url(db).set(drivername="postgresql+psycopg2")
        engine = create_engine(url, poolclass=NullPool)
        try:
            assert _drift(engine) == []
            assert ("type:e", "admin_status_enum") in _leftovers(engine)  # the query works

            migrate_tenant_database(url, "base", allow_downgrade=True)
            assert _leftovers(engine) == []
            assert _version(url) == []

            migrate_tenant_database(url, "head")
            assert _drift(engine) == []
            assert _version(url) == [(_script().get_current_head(),)]
        finally:
            engine.dispose()
    finally:
        drop_tenant_dbs((name,))


@integration
def test_migrate_restamps_the_retired_head_and_refuses_older_revisions(lifecycle_ctx):
    ctx, slug = lifecycle_ctx, "mig-retired-test"
    lifecycle.create(ctx, slug, "Retired", [f"{slug}.example.test"], "first-admin@example.org")
    url = ctx.tenant_url(lookup_tenant_database(TEST_CONTROL_DATABASE_URL, slug))
    head = _script().get_current_head()

    # A database migrated by the retired history (its schema is the baseline's).
    migrate_tenant_database(url, TENANT_BASELINE, allow_downgrade=True)
    _set_version(url, RETIRED_TENANT_HEAD)
    ctx.out.clear()
    [result] = lifecycle.migrate(ctx, slug=slug)
    assert result.ok and (result.before, result.after) == (RETIRED_TENANT_HEAD, head)
    restamp = f"restamping retired revision {RETIRED_TENANT_HEAD} -> {TENANT_BASELINE}"
    assert any(restamp in line for line in ctx.out)
    assert _version(url) == [(head,)]

    # Anything older still had instance_id: refused, nothing touched.
    _set_version(url, "ccf1f1b872e5")
    ctx.out.clear()
    [result] = lifecycle.migrate(ctx, slug=slug)
    assert result.error == "ProvisioningError"
    assert any("retired revision 'ccf1f1b872e5'" in line for line in ctx.out)
    assert _version(url) == [("ccf1f1b872e5",)]
    with pytest.raises(ProvisioningError, match="can't be migrated"):
        migrate_tenant_database(url, "head")


# --------------------------------------------------------------------------- P0-10

OVERLAP_GUARD = "0002_booking_overlap_guard"


def _psql(url: URL, *statements: str | tuple[str, tuple]) -> list[tuple]:
    """Run `statements` (SQL, or (SQL, params)) in one transaction; the last one's rows."""
    conn = psycopg2.connect(
        host=url.host, port=url.port, user=url.username, password=url.password, dbname=url.database
    )
    try:
        with conn, conn.cursor() as cur:
            for statement in statements:
                cur.execute(*((statement,) if isinstance(statement, str) else statement))
            return cur.fetchall() if cur.description else []
    finally:
        conn.close()


def _btree_gist(url: URL) -> list[tuple]:
    return _psql(url, "SELECT extname FROM pg_extension WHERE extname = 'btree_gist'")


@pytest.fixture
def baseline_tenant(_databases):
    """A scratch tenant database at the baseline (before the overlap guard)."""
    name = "tenant_overlap_guard_test"
    db = TenantDatabase(tenant_id=uuid.uuid4(), db_name=name, db_role=name)
    drop_tenant_dbs((name,))
    _databases.provision(db, revision=TENANT_BASELINE)
    yield _databases.url(db).set(drivername="postgresql+psycopg2")
    drop_tenant_dbs((name,))


@integration
def test_overlap_guard_creates_and_drops_btree_gist_as_the_tenant_role(baseline_tenant):
    url = baseline_tenant
    assert _btree_gist(url) == []
    migrate_tenant_database(url, OVERLAP_GUARD)  # as the (non-superuser) tenant role
    assert _btree_gist(url) == [("btree_gist",)]
    migrate_tenant_database(url, TENANT_BASELINE, allow_downgrade=True)
    assert _btree_gist(url) == []


@integration
def test_overlap_guard_leaves_a_preinstalled_btree_gist_alone(_databases, baseline_tenant):
    url = baseline_tenant
    admin = make_url(_databases.admin_url).set(
        drivername="postgresql+psycopg2", database=url.database
    )
    _psql(admin, "CREATE EXTENSION btree_gist")
    migrate_tenant_database(url, OVERLAP_GUARD)
    migrate_tenant_database(url, TENANT_BASELINE, allow_downgrade=True)
    assert _btree_gist(url) == [("btree_gist",)]
    migrate_tenant_database(url, OVERLAP_GUARD)  # and upgrading again works


@integration
def test_overlap_guard_refuses_existing_double_bookings_without_changing_anything(
    baseline_tenant,
):
    url = baseline_tenant
    user, entity = str(uuid.uuid4()), str(uuid.uuid4())
    booking = (
        "INSERT INTO bookings (id, location_id, entity_id, entity_type, booked_by, start_time,"
        " end_time, status, created_at) VALUES (%s, %s, %s, 'room', %s, '2027-01-18 08:00Z',"
        " '2027-01-18 10:00Z', 'confirmed', now())"
    )
    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    _psql(
        url,
        ("INSERT INTO users (id, email) VALUES (%s, 'someone@example.org')", (user,)),
        (booking, (first, entity, entity, user)),
        (booking, (second, entity, entity, user)),
    )
    with pytest.raises(RuntimeError, match=r"1 pair\(s\) of overlapping"):
        migrate_tenant_database(url, "head")
    assert _version(url) == [(TENANT_BASELINE,)]
    assert _btree_gist(url) == []  # rolled back with the rest (transactional DDL)

    _psql(url, ("UPDATE bookings SET status = 'cancelled' WHERE id = %s", (second,)))
    migrate_tenant_database(url, "head")
    assert _version(url) == [(_script().get_current_head(),)]
