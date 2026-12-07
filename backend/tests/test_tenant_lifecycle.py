"""P0-2c: tenant lifecycle tooling (ADR 0001 §7, §10) and the read-only control-plane role.

Tenants created here get databases named `tenant_<slug>`; every slug ends in `-test`, so
the names end in `test` and the `lifecycle_ctx` fixture drops them afterwards.
"""

import csv
import json
import os
import shutil
import socket
import stat
import uuid

import asyncpg
import psycopg2
import pytest
from psycopg2 import sql
from sqlalchemy import make_url

from app.core.config import Settings, get_settings
from app.core.database import Base
from app.tenancy import lifecycle
from app.tenancy.__main__ import run
from app.tenancy.lifecycle import LifecycleError
from app.tenancy.provisioning import (
    ProvisioningError,
    admin_url_for,
    lookup_tenant_database,
    migrate_tenant_database,
)
from tests.conftest import (
    CONTROL_APP_PASSWORD,
    CONTROL_APP_ROLE,
    TEST_CONTROL_DATABASE_URL,
    TEST_DATABASE_URL,
    _admin_exec,
    auth_header,
)

integration = pytest.mark.integration


# --------------------------------------------------------------------------- helpers


def _query(url, statement: str, params=()) -> list[tuple]:
    u = make_url(url) if isinstance(url, str) else url
    conn = psycopg2.connect(
        host=u.host, port=u.port, user=u.username, password=u.password, dbname=u.database
    )
    try:
        with conn.cursor() as cur:
            cur.execute(statement, params)
            return cur.fetchall()
    finally:
        conn.close()


def _tenant_query(ctx, slug: str, statement: str) -> list[tuple]:
    db = lookup_tenant_database(TEST_CONTROL_DATABASE_URL, slug)
    return _query(ctx.tenant_url(db), statement)


def _status(slug: str) -> str | None:
    rows = _query(TEST_CONTROL_DATABASE_URL, "SELECT status FROM tenants WHERE slug = %s", (slug,))
    return rows[0][0] if rows else None


def _create(ctx, slug: str, **kwargs):
    return lifecycle.create(
        ctx,
        slug,
        kwargs.pop("name", slug.title()),
        kwargs.pop("hosts", [f"{slug}.example.test"]),
        kwargs.pop("admin_email", "first-admin@example.org"),
        **kwargs,
    )


# --------------------------------------------------------------------------- unit


def test_admin_url_for_picks_the_tenants_cluster():
    default = "postgresql+asyncpg://admin:pw@db:5432/postgres"
    other = "postgresql+asyncpg://admin:pw@dedicated.example:5432/postgres"
    env = {
        "TENANT_ADMIN_DATABASE_URL": default,
        "TENANT_ADMIN_DATABASE_URLS": json.dumps({"dedicated.example": other}),
    }
    assert admin_url_for(None, Settings.from_env(env)) == default
    assert admin_url_for("db", Settings.from_env(env)) == default
    assert admin_url_for("dedicated.example", Settings.from_env(env)) == other
    with pytest.raises(ProvisioningError, match="no admin URL for cluster 'elsewhere'"):
        admin_url_for("elsewhere", Settings.from_env(env))
    with pytest.raises(ProvisioningError, match="JSON"):
        admin_url_for("x", Settings.from_env({**env, "TENANT_ADMIN_DATABASE_URLS": "not json"}))
    with pytest.raises(ProvisioningError, match="TENANT_ADMIN_DATABASE_URL"):
        admin_url_for(None, Settings.from_env({}))


@pytest.mark.parametrize(
    "env",
    [
        {},  # not development
        {"APP_ENV": "production", "DATABASE_URL": "postgresql+asyncpg://u:p@h/x"},
        {"APP_ENV": "development"},  # no explicit DATABASE_URL
    ],
)
def test_bare_alembic_refuses_outside_development(monkeypatch, env):
    from alembic.config import Config

    from alembic import command
    from app.tenancy.provisioning import BACKEND_DIR

    for var in ("APP_ENV", "DATABASE_URL"):
        monkeypatch.delenv(var, raising=False)
    for var, value in env.items():
        monkeypatch.setenv(var, value)
    get_settings.cache_clear()
    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    with pytest.raises(RuntimeError, match="Refusing a bare `alembic` run"):
        command.upgrade(cfg, "head")


# --------------------------------------------------------------------------- create


@integration
async def test_create_is_idempotent_and_resumable(
    lifecycle_ctx, client, resolver, outbox, monkeypatch
):
    slug, host = "lc-create-test", "lc-create-test.example.test"

    def boom(*args, **kwargs):
        raise RuntimeError("injected failure")

    with monkeypatch.context() as m:
        m.setattr(lifecycle, "_ensure_first_admin", boom)
        with pytest.raises(RuntimeError, match="injected"):
            _create(lifecycle_ctx, slug)
    # Half-created: registered as provisioning, never served.
    assert _status(slug) == "provisioning"
    r = await client.post("/api/auth/magic-link", headers={"Host": host}, json={"email": "x@y.se"})
    assert r.status_code == 404

    result = _create(lifecycle_ctx, slug)
    assert result.admin_user_id is not None
    assert _status(slug) == "active"

    again = _create(lifecycle_ctx, slug)
    assert again.tenant_id == result.tenant_id and again.admin_user_id is None
    assert any("nothing to do" in line for line in lifecycle_ctx.out)

    assert _tenant_query(lifecycle_ctx, slug, "SELECT id, name FROM instance_config") == [
        (1, slug.title())
    ]
    assert _tenant_query(lifecycle_ctx, slug, "SELECT id, is_admin FROM users") == [
        (str(result.admin_user_id), True)
    ]
    assert not any("first-admin@example.org" in line for line in lifecycle_ctx.out)

    # The first admin can log in on the new host (once the 404 cached above expires).
    resolver.clear()
    r = await client.post(
        "/api/auth/magic-link", headers={"Host": host}, json={"email": "first-admin@example.org"}
    )
    assert r.status_code == 200
    assert len(outbox) == 1


@integration
def test_create_rejects_bad_input_before_doing_anything(lifecycle_ctx):
    with pytest.raises(LifecycleError, match="email"):
        _create(lifecycle_ctx, "lc-bad-test", admin_email="not-an-email")
    with pytest.raises(LifecycleError, match="hostname"):
        _create(lifecycle_ctx, "lc-bad-test", hosts=["127.0.0.1"])
    assert _status("lc-bad-test") is None


# --------------------------------------------------------------------------- migrate


@integration
def test_migrate_all_reports_and_continues_past_a_broken_tenant(lifecycle_ctx):
    ctx = lifecycle_ctx
    _create(ctx, "lc-mig-one-test")
    _create(ctx, "lc-mig-two-test")
    lifecycle.set_status(ctx, "lc-mig-two-test", "suspended")
    # Registered, but its database was never created.
    lifecycle.register(
        ctx,
        "lc-mig-broken-test",
        ["lc-mig-broken-test.example.test"],
        uuid.uuid4(),
        "Broken",
        db_name="tenant_lc_mig_missing_test",
        db_role="tenant_lc_mig_missing_test",
    )
    head = _tenant_query(ctx, "lc-mig-one-test", "SELECT version_num FROM alembic_version")[0][0]
    ctx.out.clear()

    down = lifecycle.migrate(ctx, revision="-1", allow_downgrade=True)
    by_slug = {r.slug: r for r in down}
    assert by_slug["lc-mig-broken-test"].error == "OperationalError"
    for slug in ("lc-mig-one-test", "lc-mig-two-test"):
        assert by_slug[slug].ok and by_slug[slug].before == head
        assert by_slug[slug].after != head  # at the baseline, -1 is base (None)
    assert by_slug["lc-mig-two-test"].status == "suspended"
    assert any("FAILED (OperationalError)" in line for line in ctx.out)
    assert any("suspended tenants are migrated too" in line for line in ctx.out)
    assert ctx.out[-1] == "2 ok, 1 failed (target -1)"

    assert run(["migrate", "--all"], ctx) == 1  # one tenant failed
    for slug in ("lc-mig-one-test", "lc-mig-two-test"):
        assert _tenant_query(ctx, slug, "SELECT version_num FROM alembic_version")[0][0] == head
    assert run(["migrate", "--tenant", "lc-mig-one-test"], ctx) == 0
    assert run(["migrate", "--tenant", "lc-mig-unknown-test"], ctx) == 1


@integration
def test_migrate_refuses_downgrades_without_allow_downgrade(lifecycle_ctx, capsys):
    ctx = lifecycle_ctx
    _create(ctx, "lc-down-one-test")
    _create(ctx, "lc-down-two-test")
    version = "SELECT version_num FROM alembic_version"
    head = _tenant_query(ctx, "lc-down-one-test", version)[0][0]
    for target in ("-1", "base"):
        assert run(["migrate", "--all", "--revision", target], ctx) == 1
        assert "is a downgrade for lc-down-one-test, lc-down-two-test" in capsys.readouterr().err
    for slug in ("lc-down-one-test", "lc-down-two-test"):
        assert _tenant_query(ctx, slug, version) == [(head,)]  # nothing touched

    # base: refused outside development, even with the flag.
    ctx.app_env = "production"
    assert run(["migrate", "--all", "--revision", "base", "--allow-downgrade"], ctx) == 1
    assert "APP_ENV=development" in capsys.readouterr().err
    assert _tenant_query(ctx, "lc-down-one-test", version) == [(head,)]
    # ... and so is a relative target that reaches base (at the baseline, -1 already does).
    assert run(["migrate", "--all", "--revision", "-99", "--allow-downgrade"], ctx) == 1
    assert "reaches base for lc-down-one-test, lc-down-two-test" in capsys.readouterr().err
    assert _tenant_query(ctx, "lc-down-one-test", version) == [(head,)]

    # Upgrades (no-ops at head) need no flag.
    assert run(["migrate", "--all"], ctx) == 0
    assert run(["migrate", "--all", "--revision", head], ctx) == 0


# --------------------------------------------------------------------------- suspend


@integration
async def test_suspend_takes_the_host_offline(
    lifecycle_ctx, make_tenant, make_user, client, resolver
):
    tenant = await make_tenant("Susp")
    user = await make_user(tenant)
    slug = f"susp-{tenant.id.hex[:8]}"
    headers = auth_header(user, tenant)
    assert (await client.get("/api/users/me", headers=headers)).status_code == 200

    lifecycle.set_status(lifecycle_ctx, slug, "suspended")
    resolver.clear()  # a running app notices within the cache TTL (60 s)
    assert (await client.get("/api/users/me", headers=headers)).status_code == 404

    lifecycle.set_status(lifecycle_ctx, slug, "active")
    resolver.clear()
    assert (await client.get("/api/users/me", headers=headers)).status_code == 200


# --------------------------------------------------------------------------- export


@integration
async def test_export_is_complete_verifiable_and_tenant_only(
    lifecycle_ctx, make_tenant, make_user, tmp_path
):
    from app.models import Room

    tenant_a = await make_tenant("Expa")
    tenant_b = await make_tenant("Expb")
    await make_user(tenant_a, email="a-person@example.org")
    await make_user(tenant_b, email="b-person@example.org")
    tenant_a.db.add(Room(name='A rum, "citat"; åäö', location_id=tenant_a.location.id))
    tenant_b.db.add(Room(name="B room", location_id=tenant_b.location.id))
    await tenant_a.db.commit()
    await tenant_b.db.commit()

    out = tmp_path / "export-a"
    manifest_path = lifecycle.export(lifecycle_ctx, f"expa-{tenant_a.id.hex[:8]}", out)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest["tenant"]["id"] == str(tenant_a.id)
    assert manifest["alembic_revision"]
    assert set(manifest["tables"]) == {t.name for t in Base.metadata.sorted_tables}
    for name, entry in manifest["tables"].items():
        with (out / entry["file"]).open(encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        assert rows[0], name  # header
        assert len(rows) - 1 == entry["rows"], name
    assert manifest["tables"]["users"]["rows"] == 1
    assert manifest["tables"]["rooms"]["rows"] == 1
    assert lifecycle.verify_export(manifest_path, tenant_a.id) == manifest

    everything = "".join(p.read_text(encoding="utf-8") for p in out.glob("*.csv"))
    assert "a-person@example.org" in everything and 'A rum, ""citat""; åäö' in everything
    for foreign in ("b-person@example.org", "B room", str(tenant_b.location.id)):
        assert foreign not in everything
    assert not any("a-person@example.org" in line for line in lifecycle_ctx.out)

    with pytest.raises(LifecycleError, match="not empty"):
        lifecycle.export(lifecycle_ctx, f"expa-{tenant_a.id.hex[:8]}", out)
    with pytest.raises(LifecycleError, match="not an export of this tenant"):
        lifecycle.verify_export(manifest_path, tenant_b.id)


# --------------------------------------------------------------------------- drop


@integration
async def test_drop_requires_suspension_confirmation_and_export(
    lifecycle_ctx, client, resolver, tmp_path
):
    ctx, slug, host = lifecycle_ctx, "lc-drop-test", "lc-drop-test.example.test"
    created = _create(ctx, slug)
    db = lookup_tenant_database(TEST_CONTROL_DATABASE_URL, slug)
    manifest = lifecycle.export(ctx, slug, tmp_path / "export")

    with pytest.raises(LifecycleError, match="suspend it first"):
        lifecycle.drop(ctx, slug, confirm=slug, export_manifest=manifest)
    lifecycle.set_status(ctx, slug, "suspended")
    with pytest.raises(LifecycleError, match="--confirm"):
        lifecycle.drop(ctx, slug, confirm="lc-drop", export_manifest=manifest)
    with pytest.raises(LifecycleError, match="without an export"):
        lifecycle.drop(ctx, slug, confirm=slug, export_manifest=None)
    tampered = tmp_path / "tampered"
    shutil.copytree(tmp_path / "export", tampered)
    with (tampered / "users.csv").open("a", encoding="utf-8") as f:
        f.write("extra\n")
    with pytest.raises(LifecycleError, match="doesn't match its hash"):
        lifecycle.drop(ctx, slug, confirm=slug, export_manifest=tampered / "manifest.json")
    assert _status(slug) == "suspended"  # nothing happened so far

    lifecycle.drop(ctx, slug, confirm=slug, export_manifest=manifest)

    assert _status(slug) is None
    assert _query(
        TEST_CONTROL_DATABASE_URL,
        "SELECT count(*) FROM tenant_hostnames WHERE tenant_id = %s",
        (str(created.tenant_id),),
    ) == [(0,)]
    assert (
        _query(TEST_DATABASE_URL, "SELECT 1 FROM pg_database WHERE datname = %s", (db.db_name,))
        == []
    )
    assert (
        _query(TEST_DATABASE_URL, "SELECT 1 FROM pg_roles WHERE rolname = %s", (db.db_role,)) == []
    )
    resolver.clear()
    r = await client.post("/api/auth/magic-link", headers={"Host": host}, json={"email": "a@b.se"})
    assert r.status_code == 404

    # Safe to rerun.
    lifecycle.drop(ctx, slug, confirm=slug, export_manifest=manifest)
    assert ctx.out[-1] == f"no tenant {slug!r} in the control plane: nothing to drop"
    assert run(["drop", "--slug", slug, "--confirm", slug, "--no-export-i-understand"], ctx) == 0


# --------------------------------------------------------------------------- seed-demo


@integration
def test_seed_demo_is_dev_only_and_a_no_op_on_a_tenant_with_data(lifecycle_ctx):
    ctx, slug = lifecycle_ctx, "lc-seed-test"
    _create(ctx, slug, admin_email="admin@example.org")
    ctx.app_env = "production"
    with pytest.raises(LifecycleError, match="APP_ENV=development"):
        lifecycle.seed_demo(ctx, slug)

    ctx.app_env = "development"
    lifecycle.seed_demo(ctx, slug)
    counts = (
        "SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM locations), "
        "(SELECT count(*) FROM rooms), (SELECT sum(pool_size) FROM resources), "
        "(SELECT count(*) FROM bookable_windows), (SELECT count(*) FROM bookings)"
    )
    assert _tenant_query(ctx, slug, counts) == [(2, 1, 2, 2, 9, 1)]
    lifecycle.seed_demo(ctx, slug)
    assert ctx.out[-1].endswith("already has data: nothing to seed")
    assert _tenant_query(ctx, slug, counts) == [(2, 1, 2, 2, 9, 1)]


# --------------------------------------------------------------------------- roles


@integration
async def test_control_app_role_reads_only_and_only_the_control_plane(_databases):
    control = make_url(TEST_CONTROL_DATABASE_URL)

    async def connect(database: str):
        return await asyncpg.connect(
            host=control.host,
            port=control.port,
            user=CONTROL_APP_ROLE,
            password=CONTROL_APP_PASSWORD,
            database=database,
        )

    conn = await connect(control.database)
    try:
        assert await conn.fetchval("SELECT count(*) FROM tenants") >= 0
        assert await conn.fetchval("SELECT count(*) FROM tenant_hostnames") >= 0
        for statement in (
            "INSERT INTO tenant_hostnames (hostname, tenant_id) "
            "VALUES ('x.example', gen_random_uuid())",
            "UPDATE tenants SET status = 'active'",
            "DELETE FROM tenant_hostnames",
            "SELECT * FROM alembic_version",
            "CREATE TABLE evil (id int)",
        ):
            with pytest.raises(asyncpg.PostgresError, match="permission denied"):
                await conn.execute(statement)
    finally:
        await conn.close()

    for database in (*(db.db_name for db in _databases.tenants), "postgres"):
        with pytest.raises(asyncpg.PostgresError, match="permission denied"):
            await connect(database)


@integration
def test_provisioning_fails_loudly_if_the_revoke_did_not_take_effect(_databases):
    db = _databases.tenants[0]
    grant = sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
        sql.Identifier(_databases.control_db), sql.Identifier(db.db_role)
    )
    revoke = sql.SQL("REVOKE CONNECT ON DATABASE {} FROM {}").format(
        sql.Identifier(_databases.control_db), sql.Identifier(db.db_role)
    )
    _admin_exec([grant])  # e.g. a managed cluster where our REVOKE was a silent no-op
    try:
        with pytest.raises(ProvisioningError, match="did not take effect"):
            _databases.provision(db)
    finally:
        _admin_exec([revoke])
    _databases.provision(db)  # and fine again once fixed


@integration
def test_migrate_tenant_database_moves_both_ways(lifecycle_ctx):
    ctx, slug = lifecycle_ctx, "lc-dir-test"
    _create(ctx, slug)
    url = ctx.tenant_url(lookup_tenant_database(TEST_CONTROL_DATABASE_URL, slug))
    version = "SELECT version_num FROM alembic_version"
    head = _query(url, version)[0][0]
    with pytest.raises(ProvisioningError, match="is a downgrade"):
        migrate_tenant_database(url, "base")
    assert _query(url, version) == [(head,)]
    migrate_tenant_database(url, "base", allow_downgrade=True)
    assert _query(url, version) == []
    migrate_tenant_database(url, "head")
    assert _query(url, version) == [(head,)]


# --------------------------------------------------------------------------- managed cluster

MANAGER_ROLE, MANAGER_PASSWORD = "lc_manager_test", "lc-manager-test-password"


@pytest.fixture
def managed_admin_url(_databases):
    """An admin like on a managed cluster: CREATEDB + CREATEROLE, not a superuser, and not the
    owner of `postgres`, the admin DB or the control plane."""
    role = sql.Identifier(MANAGER_ROLE)
    admin_db = sql.Identifier(make_url(TEST_DATABASE_URL).database)
    _admin_exec(
        [
            sql.SQL("DROP ROLE IF EXISTS {}").format(role),
            sql.SQL("CREATE ROLE {} LOGIN CREATEDB CREATEROLE PASSWORD {}").format(
                role, sql.Literal(MANAGER_PASSWORD)
            ),
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(admin_db, role),
        ]
    )
    yield make_url(TEST_DATABASE_URL).set(username=MANAGER_ROLE, password=MANAGER_PASSWORD)
    _admin_exec(
        [
            sql.SQL("REVOKE ALL ON DATABASE {} FROM {}").format(admin_db, role),
            sql.SQL("DROP ROLE IF EXISTS {}").format(role),
        ]
    )


@integration
async def test_non_superuser_admin_can_run_the_whole_lifecycle(
    lifecycle_ctx, managed_admin_url, tmp_path
):
    ctx, slug = lifecycle_ctx, "lc-managed-test"
    ctx.admin_url_for = lambda host: managed_admin_url.render_as_string(hide_password=False)

    created = _create(ctx, slug)
    db = lookup_tenant_database(TEST_CONTROL_DATABASE_URL, slug)
    rolsuper = _query(
        TEST_DATABASE_URL, "SELECT rolsuper FROM pg_roles WHERE rolname = %s", (MANAGER_ROLE,)
    )
    assert rolsuper == [(False,)]
    assert _query(
        TEST_DATABASE_URL,
        "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s",
        (db.db_name,),
    ) == [(db.db_role,)]
    # The tenant role can reach its own database only.
    for other in (
        "postgres",
        make_url(TEST_DATABASE_URL).database,
        make_url(TEST_CONTROL_DATABASE_URL).database,
    ):
        assert _query(
            TEST_DATABASE_URL,
            "SELECT has_database_privilege(%s, %s, 'CONNECT')",
            (db.db_role, other),
        ) == [(False,)]
    assert _tenant_query(ctx, slug, "SELECT count(*) FROM users") == [(1,)]

    manifest = lifecycle.export(ctx, slug, tmp_path / "export")
    lifecycle.set_status(ctx, slug, "suspended")
    lifecycle.drop(ctx, slug, confirm=slug, export_manifest=manifest)
    assert _status(slug) is None
    assert (
        _query(TEST_DATABASE_URL, "SELECT 1 FROM pg_database WHERE datname = %s", (db.db_name,))
        == []
    )
    assert created.tenant_id


@integration
def test_non_superuser_admin_fails_loudly_if_it_cannot_revoke_connect(
    lifecycle_ctx, managed_admin_url
):
    """On a managed cluster the admin may not own `postgres`; its REVOKE is then only a
    warning in Postgres. Provisioning must notice (has_database_privilege) and fail."""
    ctx, slug = lifecycle_ctx, "lc-managed-open-test"
    ctx.admin_url_for = lambda host: managed_admin_url.render_as_string(hide_password=False)
    postgres = sql.Identifier("postgres")
    _admin_exec([sql.SQL("GRANT CONNECT ON DATABASE {} TO PUBLIC").format(postgres)])
    try:
        with pytest.raises(ProvisioningError, match="can still connect to postgres"):
            _create(ctx, slug)
    finally:
        _admin_exec([sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(postgres)])
    assert _status(slug) == "provisioning"  # never served; rerun `create` once fixed
    _create(ctx, slug)
    assert _status(slug) == "active"


@integration
async def test_app_refuses_a_control_plane_role_that_can_write_it(_databases):
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from app.tenancy.control_db import (
        ControlPlaneConfigError,
        assert_control_role_is_read_only,
    )
    from tests.conftest import control_app_url

    read_only = create_async_engine(control_app_url(), poolclass=NullPool)
    admin = create_async_engine(TEST_CONTROL_DATABASE_URL, poolclass=NullPool)
    try:
        await assert_control_role_is_read_only(read_only)
        with pytest.raises(ControlPlaneConfigError, match="read-only control-plane role"):
            await assert_control_role_is_read_only(admin)
    finally:
        await read_only.dispose()
        await admin.dispose()


@integration
def test_drop_refuses_an_export_that_no_longer_matches_the_database(lifecycle_ctx, tmp_path):
    """Writes can still arrive after an export (and for up to 60 s after suspending, through
    the resolver cache): drop freezes the database and compares it with the export."""
    from app.models import Location

    ctx, slug = lifecycle_ctx, "lc-stale-test"
    _create(ctx, slug)
    lifecycle.set_status(ctx, slug, "suspended")
    stale = lifecycle.export(ctx, slug, tmp_path / "stale")
    db = lookup_tenant_database(TEST_CONTROL_DATABASE_URL, slug)
    with lifecycle._tenant(ctx, db) as session:
        session.add(Location(name="Created after the export", active=True))

    with pytest.raises(LifecycleError, match=r"changed since the export \(locations\)"):
        lifecycle.drop(ctx, slug, confirm=slug, export_manifest=stale)
    # Nothing dropped, and the freeze was undone: the tenant role can connect again.
    assert _status(slug) == "suspended"
    assert _tenant_query(ctx, slug, "SELECT count(*) FROM locations") == [(1,)]

    fresh = lifecycle.export(ctx, slug, tmp_path / "fresh")
    lifecycle.drop(ctx, slug, confirm=slug, export_manifest=fresh)
    assert _status(slug) is None
    assert "export matches the database" in ctx.out


@integration
def test_drop_cli_needs_the_slug_typed_again(lifecycle_ctx, capsys):
    ctx, slug = lifecycle_ctx, "lc-cli-drop-test"
    _create(ctx, slug)
    lifecycle.set_status(ctx, slug, "suspended")
    with pytest.raises(SystemExit):  # argparse: --confirm is required
        run(["drop", "--slug", slug, "--no-export-i-understand"], ctx)
    assert run(["drop", "--slug", slug, "--confirm", "x", "--no-export-i-understand"], ctx) == 1
    assert "--confirm must repeat the slug" in capsys.readouterr().err
    assert _status(slug) == "suspended"
    assert run(["drop", "--slug", slug, "--confirm", slug, "--no-export-i-understand"], ctx) == 0
    assert _status(slug) is None


@integration
@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_export_files_are_private(lifecycle_ctx, tmp_path):
    ctx, slug = lifecycle_ctx, "lc-private-test"
    _create(ctx, slug)
    out = tmp_path / "export"
    out.mkdir(mode=0o755)
    lifecycle.export(ctx, slug, out)
    assert stat.S_IMODE(out.stat().st_mode) == 0o700
    for path in out.iterdir():
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, path.name


@integration
def test_database_errors_are_reported_without_row_values(lifecycle_ctx, capsys, monkeypatch):
    ctx, slug = lifecycle_ctx, "lc-errors-test"
    _create(ctx, slug, admin_email="someone@example.org")
    url = ctx.tenant_url(lookup_tenant_database(TEST_CONTROL_DATABASE_URL, slug))
    with pytest.raises(psycopg2.Error) as caught:
        _query(url, "UPDATE users SET id = NULL")
    assert "someone@example.org" in str(caught.value)  # DETAIL: "Failing row contains (...)"
    described = lifecycle.describe_error(caught.value)
    assert described.startswith("NotNullViolation sqlstate=23502")
    assert "table=users" in described and "column=id" in described
    assert "someone@example.org" not in described

    # The primary message of a conversion error contains the value itself.
    with pytest.raises(psycopg2.Error) as caught:
        _query(url, "SELECT email::int FROM users")
    assert "someone@example.org" in str(caught.value)
    described = lifecycle.describe_error(caught.value)
    assert described == "InvalidTextRepresentation sqlstate=22P02"

    # And through the CLI: a SQLAlchemy-wrapped error, printed without the value.
    def failing_create(*args, **kwargs):
        from sqlalchemy.exc import DBAPIError

        raise DBAPIError("SELECT ...", None, caught.value)

    monkeypatch.setattr(lifecycle, "create", failing_create)
    create = ["create", "--slug", slug, "--name", "x", "--host", "x.example.test"]
    assert run([*create, "--admin-email", "a@example.org"], ctx) == 1
    err = capsys.readouterr().err
    assert err.strip() == "error: InvalidTextRepresentation sqlstate=22P02"


@integration
async def test_tenant_on_another_cluster_through_the_cli(lifecycle_ctx, client, resolver, tmp_path):
    """`--db-host` puts a tenant on another cluster, whose admin URL comes from
    TENANT_ADMIN_DATABASE_URLS. Simulated with the test server's IP address: a different
    host name from TENANT_DB_HOST, so nothing can silently use the default cluster."""
    ctx, slug = lifecycle_ctx, "lc-cluster-test"
    admin = make_url(TEST_DATABASE_URL)
    other = socket.gethostbyname(admin.host)
    assert other != ctx.settings.host
    env = {"TENANT_ADMIN_DATABASE_URL": TEST_DATABASE_URL}
    used: list[str | None] = []

    def admin_url(host):
        used.append(host)
        return admin_url_for(host, Settings.from_env(env))

    ctx.admin_url_for = admin_url
    create = ["create", "--slug", slug, "--name", "Cluster", "--host", f"{slug}.example.test"]
    create += ["--admin-email", "admin@example.org", "--db-host", other]
    assert run(create, ctx) == 1  # no admin URL for that cluster: nothing written
    assert _status(slug) is None

    env["TENANT_ADMIN_DATABASE_URLS"] = json.dumps(
        {other: admin.set(host=other).render_as_string(hide_password=False)}
    )
    assert run(create, ctx) == 0
    db = lookup_tenant_database(TEST_CONTROL_DATABASE_URL, slug)
    assert db.db_host == other
    assert ctx.tenant_url(db).host == other
    assert set(used) == {other}

    assert run(["migrate", "--tenant", slug, "--revision", "-1", "--allow-downgrade"], ctx) == 0
    assert run(["migrate", "--all"], ctx) == 0
    resolver.clear()
    r = await client.post(
        "/api/auth/magic-link",
        headers={"Host": f"{slug}.example.test"},
        json={"email": "admin@example.org"},
    )
    assert r.status_code == 200

    assert run(["export", "--slug", slug, "--out", str(tmp_path / "x")], ctx) == 0
    assert run(["suspend", "--slug", slug], ctx) == 0
    drop = ["drop", "--slug", slug, "--confirm", slug]
    assert run([*drop, "--export-manifest", str(tmp_path / "x" / "manifest.json")], ctx) == 0
    assert _status(slug) is None
    assert set(used) == {other}


@integration
def test_drop_ends_the_tenants_sessions_before_comparing(lifecycle_ctx, tmp_path):
    ctx, slug = lifecycle_ctx, "lc-sessions-test"
    _create(ctx, slug)
    lifecycle.set_status(ctx, slug, "suspended")
    manifest = lifecycle.export(ctx, slug, tmp_path / "export")
    db = lookup_tenant_database(TEST_CONTROL_DATABASE_URL, slug)
    u = ctx.tenant_url(db)
    # An app instance mid-transaction (resolver cache still warm): its write never commits.
    open_session = psycopg2.connect(
        host=u.host, port=u.port, user=u.username, password=u.password, dbname=u.database
    )
    try:
        with open_session.cursor() as cur:
            cur.execute(
                "INSERT INTO locations (id, name, active) VALUES (gen_random_uuid(), 'x', true)"
            )
        lifecycle.drop(ctx, slug, confirm=slug, export_manifest=manifest)
        assert "export matches the database" in ctx.out
        with pytest.raises(psycopg2.OperationalError):  # terminated by drop
            with open_session.cursor() as cur:
                cur.execute("SELECT 1")
    finally:
        open_session.close()
    assert _status(slug) is None


class _NoTerminate:
    """A cursor that skips pg_terminate_backend: a session that won't go away."""

    def __init__(self, cur):
        self._cur = cur

    def execute(self, statement, params=None):
        if "pg_terminate_backend" not in str(statement):
            self._cur.execute(statement, params)

    def fetchone(self):
        return self._cur.fetchone()


@integration
def test_drop_fails_and_unfreezes_if_a_session_survives(lifecycle_ctx, tmp_path, monkeypatch):
    ctx, slug = lifecycle_ctx, "lc-survivor-test"
    _create(ctx, slug)
    lifecycle.set_status(ctx, slug, "suspended")
    manifest = lifecycle.export(ctx, slug, tmp_path / "export")
    db = lookup_tenant_database(TEST_CONTROL_DATABASE_URL, slug)
    u = ctx.tenant_url(db)
    survivor = psycopg2.connect(
        host=u.host, port=u.port, user=u.username, password=u.password, dbname=u.database
    )
    try:
        admin = psycopg2.connect(
            **{
                k: v
                for k, v in make_url(TEST_DATABASE_URL)
                .translate_connect_args(username="user", database="dbname")
                .items()
            }
        )
        try:
            with admin.cursor() as cur, pytest.raises(LifecycleError, match="didn't end"):
                lifecycle._end_tenant_sessions(_NoTerminate(cur), db)
        finally:
            admin.close()

        real = lifecycle._end_tenant_sessions
        monkeypatch.setattr(
            lifecycle, "_end_tenant_sessions", lambda cur, db: real(_NoTerminate(cur), db)
        )
        with pytest.raises(LifecycleError, match="didn't end"):
            lifecycle.drop(ctx, slug, confirm=slug, export_manifest=manifest)
    finally:
        survivor.close()
    # Nothing dropped, and the tenant role can connect again.
    assert _status(slug) == "suspended"
    assert _tenant_query(ctx, slug, "SELECT count(*) FROM users") == [(1,)]


@integration
def test_control_app_migration_never_takes_over_or_drops_other_roles(_databases, monkeypatch):
    from tests.conftest import _control_alembic

    tenant = _databases.tenants[0]
    admin_role = make_url(TEST_DATABASE_URL).username  # the superuser
    c0a2 = "c0a2_tenant_databases"

    def role_exists(name: str) -> bool:
        rows = _query(TEST_DATABASE_URL, "SELECT 1 FROM pg_roles WHERE rolname = %s", (name,))
        return rows == [(1,)]

    def tenant_can_log_in() -> bool:
        return _query(_databases.url(tenant), "SELECT 1") == [(1,)]

    try:
        # A misconfigured downgrade leaves a tenant role alone (and doesn't touch control_app).
        monkeypatch.setenv("CONTROL_APP_DB_ROLE", tenant.db_role)
        get_settings.cache_clear()
        _control_alembic("downgrade", c0a2)
        assert role_exists(tenant.db_role) and tenant_can_log_in()
        assert role_exists(CONTROL_APP_ROLE)

        # A misconfigured upgrade refuses a tenant role or a privileged role.
        for bad in (tenant.db_role, admin_role):
            monkeypatch.setenv("CONTROL_APP_DB_ROLE", bad)
            get_settings.cache_clear()
            with pytest.raises(RuntimeError, match="refusing to use it"):
                _control_alembic("upgrade", "head")
        assert tenant_can_log_in()  # its password wasn't reset

        # The right role: the role this migration created is dropped on downgrade...
        monkeypatch.setenv("CONTROL_APP_DB_ROLE", CONTROL_APP_ROLE)
        get_settings.cache_clear()
        _control_alembic("upgrade", "head")
        _control_alembic("downgrade", c0a2)
        assert not role_exists(CONTROL_APP_ROLE)

        # ...while a role that existed before is adopted, and kept on downgrade.
        role = sql.Identifier(CONTROL_APP_ROLE)
        _admin_exec([sql.SQL("CREATE ROLE {} NOLOGIN").format(role)])
        _control_alembic("upgrade", "head")
        _control_alembic("downgrade", c0a2)
        assert role_exists(CONTROL_APP_ROLE)
        _admin_exec([sql.SQL("DROP ROLE {}").format(role)])
    finally:
        monkeypatch.setenv("CONTROL_APP_DB_ROLE", CONTROL_APP_ROLE)
        get_settings.cache_clear()
        _control_alembic("upgrade", "head")
    assert role_exists(CONTROL_APP_ROLE)
