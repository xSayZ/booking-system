"""P0-2b: one database per tenant (ADR 0001 §3-6, §9).

Engine registry, credentials, startup refusal, the "only the registry creates engines"
guard, and the cross-database isolation tests (two provisioned tenant databases).
"""

import ast
import asyncio
import base64
import hashlib
import hmac
import inspect
import uuid
from datetime import UTC, datetime, time, timedelta
from pathlib import Path

import asyncpg
import psycopg2
import psycopg2.extensions
import pytest
from alembic.script import ScriptDirectory
from fastapi.params import Depends as DependsParam
from sqlalchemy import make_url, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

import app.main as main_module
from app.core.config import ConfigError, Settings, get_settings
from app.core.database import get_db
from app.main import app, lifespan
from app.models import BookableWindow, Booking, Resource, Room
from app.tenancy import provisioning
from app.tenancy import registry as registry_module
from app.tenancy.credentials import (
    HmacTenantCredentials,
    TenantConfigError,
    TenantDatabase,
    TenantDbSettings,
    load_tenant_db_settings,
)
from app.tenancy.provisioning import migrate_tenant_database, scram_sha256_verifier
from app.tenancy.registry import TenantEngineRegistry, get_engine_registry
from app.tenancy.resolver import get_tenant
from tests.conftest import auth_header, drop_tenant_dbs

integration = pytest.mark.integration

SECRET = "x" * 32
APP_DIR = Path(__file__).resolve().parents[1] / "app"


# --------------------------------------------------------------------------- credentials


def test_hmac_password_is_derived_per_tenant():
    creds = HmacTenantCredentials(SECRET)
    a, b = uuid.uuid4(), uuid.uuid4()
    expected = hmac.new(SECRET.encode(), str(a).encode(), hashlib.sha256).hexdigest()
    assert creds.password_for(a) == expected
    assert creds.password_for(a) == HmacTenantCredentials(SECRET).password_for(a)
    assert creds.password_for(a) != creds.password_for(b)
    assert creds.password_for(a) != HmacTenantCredentials("y" * 32).password_for(a)
    assert SECRET not in repr(creds)


@pytest.mark.parametrize("secret", [None, "", "x" * 31])
def test_missing_or_short_master_secret_is_refused(secret):
    env = {} if secret is None else {"TENANT_DB_MASTER_SECRET": secret}
    with pytest.raises(TenantConfigError):
        load_tenant_db_settings(Settings.from_env(env))
    if secret is not None:
        with pytest.raises(TenantConfigError):
            HmacTenantCredentials(secret)


def test_settings_from_env():
    env = {"TENANT_DB_MASTER_SECRET": SECRET, "TENANT_DB_HOST": "pg", "TENANT_DB_PORT": "6432"}
    settings = load_tenant_db_settings(Settings.from_env(env))
    assert (settings.host, settings.port, settings.max_engines) == ("pg", 6432, 50)
    assert SECRET not in repr(settings)


async def test_app_refuses_to_start_without_master_secret(monkeypatch):
    async def _read_only() -> None:  # the control-plane check needs a database
        pass

    monkeypatch.setattr(main_module, "assert_control_role_is_read_only", _read_only)
    monkeypatch.setattr(registry_module, "_registry", None)
    monkeypatch.delenv("TENANT_DB_MASTER_SECRET", raising=False)
    with pytest.raises(ConfigError, match="TENANT_DB_MASTER_SECRET"):
        async with lifespan(app):
            pass

    monkeypatch.setenv("TENANT_DB_MASTER_SECRET", SECRET)
    get_settings.cache_clear()
    async with lifespan(app):
        assert registry_module._registry is not None
    assert registry_module._registry is None  # disposed on shutdown


# --------------------------------------------------------------------------- registry


class _FakeEngine:
    def __init__(self, url):
        self.url = url
        self.disposed = False

    async def dispose(self):
        self.disposed = True


def _registry(max_engines=2):
    created: list[_FakeEngine] = []

    def factory(url):
        engine = _FakeEngine(url)
        created.append(engine)
        return engine

    settings = TenantDbSettings(host="h", port=5432, max_engines=max_engines, master_secret=SECRET)
    reg = TenantEngineRegistry(settings, HmacTenantCredentials(SECRET), engine_factory=factory)
    return reg, created


def _db(name: str, host: str | None = None) -> TenantDatabase:
    tenant_id = uuid.uuid5(uuid.NAMESPACE_DNS, name)
    return TenantDatabase(tenant_id=tenant_id, db_name=name, db_role=name, db_host=host)


async def test_registry_creates_lazily_and_reuses():
    reg, created = _registry()
    assert created == []
    first = await reg.engine_for(_db("a"))
    assert await reg.engine_for(_db("a")) is first
    assert len(created) == 1
    url = created[0].url
    assert (url.username, url.database, url.host) == ("a", "a", "h")
    assert url.password == HmacTenantCredentials(SECRET).password_for(_db("a").tenant_id)


async def test_registry_is_lru_capped_and_disposes_evicted_engines():
    reg, created = _registry(max_engines=2)
    a = await reg.engine_for(_db("a"))
    b = await reg.engine_for(_db("b"))
    await reg.engine_for(_db("a"))  # a is now most recently used
    await reg.engine_for(_db("c"))  # evicts b

    assert reg.open_tenant_ids() == [_db("a").tenant_id, _db("c").tenant_id]
    assert b.disposed and not a.disposed
    assert await reg.engine_for(_db("b")) is not b  # recreated on demand
    assert len(created) == 4


async def test_concurrent_first_requests_create_one_engine():
    reg, created = _registry()
    engines = await asyncio.gather(*(reg.engine_for(_db("a")) for _ in range(20)))
    assert len(created) == 1
    assert all(e is engines[0] for e in engines)


async def test_moved_tenant_gets_a_new_engine():
    reg, created = _registry()
    old = await reg.engine_for(_db("a"))
    new = await reg.engine_for(_db("a", host="dedicated.example"))
    assert new is not old and old.disposed
    assert created[1].url.host == "dedicated.example"


async def test_dispose_all():
    reg, created = _registry()
    await reg.engine_for(_db("a"))
    await reg.engine_for(_db("b"))
    await reg.dispose_all()
    assert reg.open_tenant_ids() == []
    assert all(e.disposed for e in created)


def test_get_db_requires_a_resolved_tenant():
    params = inspect.signature(get_db).parameters
    deps = {p.default.dependency for p in params.values() if isinstance(p.default, DependsParam)}
    assert deps == {get_tenant, get_engine_registry}


# --------------------------------------------------------------------------- engine guard

# Anything that opens a database connection or builds an engine/pool.
_FORBIDDEN = frozenset(
    {
        "create_engine",
        "create_async_engine",
        "engine_from_config",
        "async_engine_from_config",
        "create_pool",
        "connect",
        "control_engine",
        "ControlSessionLocal",
    }
)
_FORBIDDEN_MODULES = ("asyncpg", "psycopg2", "psycopg")


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    return func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)


def _engine_violations(source: str, filename: str) -> list[str]:
    problems = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in _FORBIDDEN_MODULES:
                    problems.append(f"{filename}:{node.lineno}: imports {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.split(".")[0] in _FORBIDDEN_MODULES:
                problems.append(f"{filename}:{node.lineno}: imports from {module}")
            for alias in node.names:
                if alias.name in _FORBIDDEN:
                    problems.append(f"{filename}:{node.lineno}: imports {alias.name}")
        elif isinstance(node, ast.Call) and _call_name(node) == "TenantEngineRegistry":
            problems.append(f"{filename}:{node.lineno}: builds its own TenantEngineRegistry")
        elif isinstance(node, ast.Attribute) and node.attr in _FORBIDDEN:
            problems.append(f"{filename}:{node.lineno}: uses .{node.attr}")
        elif isinstance(node, ast.Name) and node.id in _FORBIDDEN:
            problems.append(f"{filename}:{node.lineno}: uses {node.id}")
    return problems


def test_api_and_core_get_tenant_engines_only_through_the_registry():
    """No code under app/api or app/core creates an engine or connection, or reaches for a
    non-tenant engine: tenant data is only reachable through `get_db` → the registry."""
    problems = []
    for package in ("api", "core"):
        for path in sorted((APP_DIR / package).rglob("*.py")):
            problems += _engine_violations(path.read_text(encoding="utf-8"), path.name)
    assert problems == []


def test_engine_guard_detects_violations():
    bad = (
        "import asyncpg\n"
        "from sqlalchemy.ext.asyncio import create_async_engine\n"
        "from app.tenancy.control_db import ControlSessionLocal\n"
        "import sqlalchemy as sa\n"
        "e = sa.create_engine('x')\n"
        "r = TenantEngineRegistry(settings, creds)\n"
    )
    assert sorted(_engine_violations(bad, "bad.py")) == [
        "bad.py:1: imports asyncpg",
        "bad.py:2: imports create_async_engine",
        "bad.py:3: imports ControlSessionLocal",
        "bad.py:5: uses .create_engine",
        "bad.py:6: builds its own TenantEngineRegistry",
    ]
    ok = (
        "from app.core.database import get_db\n"
        "from app.tenancy.registry import TenantEngineRegistry\n"
    )
    assert _engine_violations(ok, "ok.py") == []


# --------------------------------------------------------------------------- databases


@integration
async def test_requests_on_a_only_ever_use_as_engine(client, make_tenant, make_user, registry):
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    admin_a = await make_user(tenant_a, is_admin=True)
    await make_user(tenant_b, is_admin=True)
    h = auth_header(admin_a, tenant_a)
    loc = tenant_a.location.id

    for method, path in [
        ("GET", "/api/users/me"),
        ("GET", "/api/locations"),
        ("GET", f"/api/rooms?location_id={loc}"),
        ("GET", f"/api/resources?location_id={loc}"),
        ("GET", "/api/bookings"),
        ("GET", "/api/admin/bookings"),
        ("GET", f"/api/rooms/{uuid.uuid4()}"),
    ]:
        r = await client.request(method, path, headers=h)
        assert r.status_code in (200, 404), (path, r.status_code)

    assert registry.created == [tenant_a.database.db_name]
    assert set(registry.requested) == {tenant_a.id}
    assert registry.open_tenant_ids() == [tenant_a.id]


def _connect_as(url, database: str):
    return asyncpg.connect(
        host=url.host, port=url.port, user=url.username, password=url.password, database=database
    )


@integration
async def test_tenant_role_can_connect_to_its_own_database_only(_databases):
    db_a, db_b = _databases.tenants
    url_a = _databases.url(db_a)

    own = await _connect_as(url_a, db_a.db_name)  # control: the role and password are fine
    try:
        assert await own.fetchval("SELECT current_database()") == db_a.db_name
    finally:
        await own.close()

    # The other tenant, the control plane, `postgres` and the admin database (ADR 0001 §4).
    others = [
        db_b.db_name,
        _databases.control_db,
        "postgres",
        make_url(_databases.admin_url).database,
    ]
    for database in others:
        with pytest.raises(asyncpg.PostgresError, match="permission denied"):
            await _connect_as(url_a, database)


def test_scram_verifier_format():
    salt = b"0123456789abcdef"
    verifier = scram_sha256_verifier("secret", salt=salt)
    assert verifier == scram_sha256_verifier("secret", salt=salt)
    assert verifier != scram_sha256_verifier("other", salt=salt)
    assert verifier != scram_sha256_verifier("secret")  # random salt by default
    method, rest = verifier.split("$", 1)
    iterations_salt, keys = rest.split("$")
    assert (method, iterations_salt) == ("SCRAM-SHA-256", "4096:MDEyMzQ1Njc4OWFiY2RlZg==")
    assert "secret" not in verifier
    assert all(len(base64.b64decode(k)) == 32 for k in keys.split(":"))


@integration
async def test_provisioning_never_sends_the_plaintext_password(_databases, monkeypatch):
    sent: list[str] = []

    class RecordingCursor(psycopg2.extensions.cursor):
        def execute(self, query, vars=None):
            sent.append(self.mogrify(query, vars).decode())
            return super().execute(query, vars)

    real_connect = provisioning._connect

    def recording_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        conn.cursor_factory = RecordingCursor
        return conn

    monkeypatch.setattr(provisioning, "_connect", recording_connect)
    db = _databases.tenants[0]
    _databases.provision(db)  # idempotent re-run: ALTER ROLE ... PASSWORD

    password = _databases.credentials.password_for(db.tenant_id)
    [role_statement] = [s for s in sent if "ROLE" in s and "PASSWORD" in s]
    assert "PASSWORD 'SCRAM-SHA-256$4096:" in role_statement
    assert sent and all(password not in s for s in sent)
    # The stored verifier still authenticates the derived password.
    conn = await _connect_as(_databases.url(db), db.db_name)
    await conn.close()


@integration
async def test_drop_instance_id_migration_refuses_to_merge_tenants(_databases):
    name = "tenant_guard_test"
    db = TenantDatabase(tenant_id=uuid.uuid4(), db_name=name, db_role=name)
    drop_tenant_dbs((name,))
    try:
        _databases.provision(db, revision="ccf1f1b872e5")  # last schema with instance_id
        url = _databases.url(db)
        engine = create_async_engine(url, poolclass=NullPool)
        tenant_1, tenant_2 = uuid.uuid4(), uuid.uuid4()
        async with engine.begin() as conn:
            await conn.execute(
                text("INSERT INTO locations (id, instance_id, name) VALUES (:id, :tid, 'L')"),
                [{"id": uuid.uuid4(), "tid": tenant_1}, {"id": uuid.uuid4(), "tid": tenant_2}],
            )

        with pytest.raises(DBAPIError, match="more than one instance_id"):
            migrate_tenant_database(url, "head")

        version = "SELECT version_num FROM alembic_version"
        async with engine.begin() as conn:
            assert (await conn.execute(text(version))).scalar() == "ccf1f1b872e5"
            # Nothing was dropped; once only one tenant's rows remain, it upgrades.
            await conn.execute(
                text("DELETE FROM locations WHERE instance_id = :tid"), {"tid": tenant_2}
            )
        migrate_tenant_database(url, "head")
        async with engine.connect() as conn:
            head = ScriptDirectory(str(APP_DIR.parent / "alembic")).get_current_head()
            assert (await conn.execute(text(version))).scalar() == head
            assert (await conn.execute(text("SELECT count(*) FROM locations"))).scalar() == 1
        await engine.dispose()
    finally:
        drop_tenant_dbs((name,))


@integration
async def test_tenant_schema_is_migrated_without_instance_id(_databases, tenant_engines):
    for db in _databases.tenants:
        async with tenant_engines[db.db_name].connect() as conn:
            leftover = (
                await conn.execute(
                    text(
                        "SELECT table_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND column_name = 'instance_id'"
                    )
                )
            ).all()
            owners = (
                await conn.execute(
                    text("SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public'")
                )
            ).scalars()
            revision = (
                await conn.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar()
        assert leftover == []
        assert list(owners) == [db.db_role]
        assert revision == ScriptDirectory(str(APP_DIR.parent / "alembic")).get_current_head()


async def _seed_b(tenant_b):
    """A room (with a window), an inactive and an active resource, and a booking in B."""
    owner = Room(name="B room", location_id=tenant_b.location.id)
    active = Resource(name="B active", location_id=tenant_b.location.id, active=True)
    inactive = Resource(name="B inactive", location_id=tenant_b.location.id, active=False)
    tenant_b.db.add_all([owner, active, inactive])
    await tenant_b.db.flush()
    tenant_b.db.add(
        BookableWindow(
            entity_id=owner.id,
            entity_type="room",
            location_id=tenant_b.location.id,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )
    )
    await tenant_b.db.commit()
    return owner, active, inactive


@integration
async def test_bulk_delete_and_restore_with_b_ids_on_a_do_nothing_in_b(
    client, make_tenant, make_user
):
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    admin_a = await make_user(tenant_a, is_admin=True)
    _room, active_b, inactive_b = await _seed_b(tenant_b)
    active_id, inactive_id = active_b.id, inactive_b.id
    h = auth_header(admin_a, tenant_a)

    r = await client.request(
        "DELETE",
        "/api/admin/resources/bulk",
        headers=h,
        json={"ids": [str(active_id), str(inactive_id)]},
    )
    assert r.status_code == 200
    assert r.json() == {"deleted": 0}

    r = await client.patch(f"/api/admin/resources/{inactive_id}/restore", headers=h)
    assert r.status_code == 404

    rows = (await tenant_b.db.execute(select(Resource.id, Resource.active))).all()
    assert dict(rows) == {active_id: True, inactive_id: False}


@integration
async def test_b_ids_are_not_found_on_a(client, make_tenant, make_user):
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    admin_a = await make_user(tenant_a, is_admin=True)
    owner_b = await make_user(tenant_b)
    room_b, resource_b, _ = await _seed_b(tenant_b)
    start = datetime.now(UTC).replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
    booking_b = Booking(
        location_id=tenant_b.location.id,
        entity_id=room_b.id,
        entity_type="room",
        booked_by=owner_b.id,
        start_time=start,
        end_time=start + timedelta(hours=1),
        status="confirmed",
        admin_status="pending_review",
        created_at=datetime.now(UTC),
    )
    tenant_b.db.add(booking_b)
    await tenant_b.db.commit()
    h = auth_header(admin_a, tenant_a)

    # Reads by ID: rooms, resources, bookings.
    for path in (
        f"/api/rooms/{room_b.id}",
        f"/api/resources/{resource_b.id}",
        f"/api/bookings/{booking_b.id}",
    ):
        r = await client.get(path, headers=h)
        assert r.status_code == 404, path

    # Locations and windows have no read-by-ID route: B's location lists nothing on A,
    # B's room has no windows on A (all days grey), and A's lists don't include B's rows.
    loc_b = tenant_b.location.id
    assert (await client.get(f"/api/rooms?location_id={loc_b}", headers=h)).json() == []
    assert (await client.get(f"/api/resources?location_id={loc_b}", headers=h)).json() == []
    r = await client.get(
        "/api/availability/calendar",
        headers=h,
        params={
            "entity_id": str(room_b.id),
            "entity_type": "room",
            "year": start.year,
            "month": start.month,
        },
    )
    assert r.status_code == 200
    assert set(r.json().values()) == {"grey"}
    locations = (await client.get("/api/locations", headers=h)).json()
    assert [loc["id"] for loc in locations] == [str(tenant_a.location.id)]
    assert (await client.get("/api/admin/bookings", headers=h)).json() == []
