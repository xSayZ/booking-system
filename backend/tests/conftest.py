"""Shared test fixtures.

Unit tests need nothing. Tests marked `integration` need a disposable Postgres server:

- TEST_DATABASE_URL: an admin (superuser) connection. Used only to provision the two tenant
  databases below, as `TENANT_ADMIN_DATABASE_URL` is in production; tests never read tenant
  data through it.
- TEST_CONTROL_DATABASE_URL: the control plane (ADR 0001), as its admin. Built with the real
  control-plane migrations, which also create the app's read-only `control_app` role; the
  app's resolver in tests connects as that role, like in production.

Two tenant databases, `tenant_a_test` and `tenant_b_test`, each with its own login role of
the same name, are provisioned once per session through `app.tenancy.provisioning` (so they
are built by the real tenant migrations) and dropped afterwards. CI provides the server;
locally see CLAUDE.md → Commands.

Requests reach a tenant through its Host header, as in production: `make_tenant` registers a
tenant (slot A first, then B) with `host_for(tenant_id)` in the control plane, and
`auth_header(user, tenant)` sends that Host. The app gets its sessions from the real
`get_db` and an engine registry that connects with each tenant's own role.
"""

import json
import os
import secrets
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import NamedTuple

import psycopg2
import pytest
from httpx import ASGITransport, AsyncClient, Cookies
from psycopg2 import sql
from sqlalchemy import make_url
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
TEST_CONTROL_DATABASE_URL = os.environ.get("TEST_CONTROL_DATABASE_URL")
TEST_MASTER_SECRET = "test-only-tenant-db-master-secret-0123456789"
CONTROL_APP_ROLE = "control_app"
CONTROL_APP_PASSWORD = "test-only-control-app-password"

# The app and the control-plane migrations read these at import / run time.
if TEST_CONTROL_DATABASE_URL:
    os.environ["CONTROL_DATABASE_URL"] = TEST_CONTROL_DATABASE_URL
    os.environ["CONTROL_ADMIN_DATABASE_URL"] = TEST_CONTROL_DATABASE_URL
os.environ["CONTROL_APP_DB_ROLE"] = CONTROL_APP_ROLE
os.environ["CONTROL_APP_DB_PASSWORD"] = CONTROL_APP_PASSWORD
# Keys the rate-limit hashes. CI sets its own; a bare `pytest` (APP_ENV defaults to production)
# needs one.
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-0123456789abcdef")

from app.api import auth as auth_api  # noqa: E402
from app.api import bookings as bookings_api  # noqa: E402
from app.core import notifications, rate_limit, sessions  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.database import Base  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Location, User  # noqa: E402
from app.tenancy.credentials import (  # noqa: E402
    HmacTenantCredentials,
    TenantDatabase,
    TenantDbSettings,
    tenant_db_url,
)
from app.tenancy.jobs import JobTenancy  # noqa: E402
from app.tenancy.lifecycle import LifecycleContext  # noqa: E402
from app.tenancy.models import ControlBase, Tenant, TenantHostname  # noqa: E402
from app.tenancy.provisioning import BACKEND_DIR, provision_tenant_database  # noqa: E402
from app.tenancy.registry import (  # noqa: E402
    TenantEngineRegistry,
    _default_engine_factory,
    get_engine_registry,
)
from app.tenancy.resolver import TenantResolver, get_tenant_resolver  # noqa: E402
from app.workers import enqueue as enqueue_module  # noqa: E402
from app.workers.tasks import DELIVERIES  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_settings() -> Iterator[None]:
    """Each test reads settings from its own environment (`get_settings` is cached). A test
    that changes the environment mid-way calls `get_settings.cache_clear()` itself."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# Tenant database slots, in the order `make_tenant` hands them out.
TENANT_SLOTS = ("tenant_a_test", "tenant_b_test")


def pytest_collection_modifyitems(config, items):
    if TEST_DATABASE_URL:
        return
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL not set")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


def _require_test_name(name: str | None, what: str) -> str:
    # The fixtures DROP databases, roles and tables. Refuse anything not obviously a test one.
    if not (name or "").endswith("test"):
        pytest.exit(f"{what} must end in 'test' (got {name!r})", returncode=2)
    return name  # type: ignore[return-value]


def _require_test_db(url: str | None, var: str) -> str:
    if not url:
        pytest.exit(f"{var} must be set for integration tests", returncode=2)
    _require_test_name(make_url(url).database, f"{var}'s database")
    return url


def _sync_url(url: str) -> str:
    return url.replace("+asyncpg", "+psycopg2")


def _admin_exec(statements: list[sql.Composable], database: str | None = None) -> None:
    u = make_url(TEST_DATABASE_URL)
    conn = psycopg2.connect(
        host=u.host,
        port=u.port or 5432,
        user=u.username,
        password=u.password,
        dbname=database or u.database,
    )
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)
    finally:
        conn.close()


def drop_tenant_dbs(names: tuple[str, ...] = TENANT_SLOTS) -> None:
    """Drop test tenant databases and their roles (same name). Names must end in 'test'."""
    statements: list[sql.Composable] = []
    for name in names:
        _require_test_name(name, "tenant database / role")
        ident = sql.Identifier(name)
        statements.append(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(ident))
        statements.append(sql.SQL("DROP ROLE IF EXISTS {}").format(ident))
    _admin_exec(statements)


class ProvisionedDatabases(NamedTuple):
    settings: TenantDbSettings
    credentials: HmacTenantCredentials
    tenants: tuple[TenantDatabase, ...]  # one per slot
    admin_url: str
    control_db: str

    def url(self, db: TenantDatabase) -> URL:
        return tenant_db_url(db, self.settings, self.credentials)

    def provision(self, db: TenantDatabase, revision: str = "head") -> None:
        _require_test_name(db.db_name, "tenant database")
        _require_test_name(db.db_role, "tenant role")
        provision_tenant_database(
            db,
            admin_url=self.admin_url,
            settings=self.settings,
            credentials=self.credentials,
            revision=revision,
            non_tenant_databases=[self.control_db],
        )


@pytest.fixture(scope="session")
def _databases() -> Iterator[ProvisionedDatabases]:
    admin_url = _require_test_db(TEST_DATABASE_URL, "TEST_DATABASE_URL")
    control_url = _require_test_db(TEST_CONTROL_DATABASE_URL, "TEST_CONTROL_DATABASE_URL")
    if make_url(admin_url).database == make_url(control_url).database:
        pytest.exit("TEST_CONTROL_DATABASE_URL must differ from TEST_DATABASE_URL", returncode=2)

    _reset_control_plane(make_url(control_url).database)
    _control_alembic("upgrade", "head")

    admin = make_url(admin_url)
    settings = TenantDbSettings(
        host=admin.host or "localhost",
        port=admin.port or 5432,
        max_engines=10,
        master_secret=TEST_MASTER_SECRET,
    )
    credentials = HmacTenantCredentials(TEST_MASTER_SECRET)
    drop_tenant_dbs()
    tenants = tuple(
        TenantDatabase(tenant_id=uuid.uuid4(), db_name=name, db_role=name) for name in TENANT_SLOTS
    )
    databases = ProvisionedDatabases(
        settings, credentials, tenants, admin_url, make_url(control_url).database
    )
    for db in tenants:
        databases.provision(db)
    yield databases

    drop_tenant_dbs()
    _control_alembic("downgrade", "base")


def _control_alembic(direction: str, revision: str) -> None:
    from alembic.config import Config

    from alembic import command

    cfg = Config()  # env.py reads CONTROL_ADMIN_DATABASE_URL (set above)
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic_control"))
    getattr(command, direction)(cfg, revision)


def _reset_control_plane(control_db: str) -> None:
    """Remove whatever an earlier (possibly aborted) run left: schema and the app role."""
    _require_test_name(control_db, "control-plane database")
    role = sql.Identifier(CONTROL_APP_ROLE)
    _admin_exec(
        [
            sql.SQL("DROP SCHEMA public CASCADE"),
            sql.SQL("CREATE SCHEMA public"),
            sql.SQL(
                "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {r}) THEN "
                "EXECUTE format('REVOKE ALL ON DATABASE %I FROM %I', {db}, {r}); END IF; END $$"
            ).format(r=sql.Literal(CONTROL_APP_ROLE), db=sql.Literal(control_db)),
        ],
        database=control_db,
    )
    _admin_exec([sql.SQL("DROP ROLE IF EXISTS {}").format(role)])


def control_app_url() -> URL:
    """The app's runtime control-plane URL (read-only role)."""
    return make_url(TEST_CONTROL_DATABASE_URL).set(
        username=CONTROL_APP_ROLE, password=CONTROL_APP_PASSWORD
    )


@pytest.fixture
async def control_sessionmaker(_databases) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(TEST_CONTROL_DATABASE_URL, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        for table in reversed(ControlBase.metadata.sorted_tables):
            await conn.execute(table.delete())
    await engine.dispose()


@pytest.fixture
async def tenant_engines(_databases: ProvisionedDatabases) -> AsyncIterator[dict[str, AsyncEngine]]:
    """Test-side engines (as each tenant's own role) for seeding and inspecting data.
    Separate from the app's registry, so registry assertions only see the app's use."""
    engines = {
        db.db_name: create_async_engine(_databases.url(db), poolclass=NullPool)
        for db in _databases.tenants
    }
    yield engines
    # Clean all rows between tests so each test starts from empty databases.
    for engine in engines.values():
        async with engine.begin() as conn:
            for table in reversed(Base.metadata.sorted_tables):
                await conn.execute(table.delete())
        await engine.dispose()


class RecordingRegistry(TenantEngineRegistry):
    """The real registry, recording which tenants' engines were created and requested."""

    def __init__(self, *args, **kwargs) -> None:
        self.created: list[str] = []  # database names, in creation order
        self.requested: list[uuid.UUID] = []

        def _factory(url: URL) -> AsyncEngine:
            self.created.append(url.database)
            return _default_engine_factory(url)

        super().__init__(*args, engine_factory=_factory, **kwargs)

    async def engine_for(self, db: TenantDatabase) -> AsyncEngine:
        self.requested.append(db.tenant_id)
        return await super().engine_for(db)


@pytest.fixture
async def registry(_databases: ProvisionedDatabases) -> AsyncIterator[RecordingRegistry]:
    reg = RecordingRegistry(_databases.settings, _databases.credentials)
    yield reg
    await reg.dispose_all()


class _NullLock:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeRedis:
    """The few Redis calls the app makes, in memory. Records lock keys and TTLs (seconds,
    as last set; time doesn't pass, so keys never expire on their own)."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.lock_keys: list[str] = []
        self.ttl_writes: list[str] = []  # keys whose TTL was set, in order

    async def setex(self, key: str, ttl: int, value: str) -> None:
        self.store[key] = value
        self.ttls[key] = ttl
        self.ttl_writes.append(key)

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def getdel(self, key: str) -> str | None:
        self.ttls.pop(key, None)
        return self.store.pop(key, None)

    async def delete(self, *keys: str) -> int:
        for k in keys:
            self.ttls.pop(k, None)
        return sum(self.store.pop(k, None) is not None for k in keys)

    async def incr(self, key: str) -> int:
        self.store[key] = str(int(self.store.get(key, "0")) + 1)
        return int(self.store[key])

    async def ttl(self, key: str) -> int:
        if key not in self.store:
            return -2
        return self.ttls.get(key, -1)

    async def expire(self, key: str, seconds: int) -> bool:
        if key not in self.store:
            return False
        self.ttls[key] = seconds
        self.ttl_writes.append(key)
        return True

    def lock(self, key: str, timeout: float | None = None) -> _NullLock:
        self.lock_keys.append(key)
        return _NullLock()


# The current test's FakeRedis, so `auth_header` can create sessions synchronously.
_active_fake_redis: FakeRedis | None = None


@pytest.fixture
def fake_redis(monkeypatch) -> Iterator[FakeRedis]:
    global _active_fake_redis
    fake = FakeRedis()
    for module in (auth_api, bookings_api, sessions, rate_limit, notifications):
        monkeypatch.setattr(module, "redis_client", fake)
    _active_fake_redis = fake
    yield fake
    _active_fake_redis = None


class SentLink(NamedTuple):
    to: str
    token: str
    base_url: str


@pytest.fixture
def outbox(monkeypatch) -> list[SentLink]:
    """Magic links the app would have emailed (no SMTP in tests)."""
    sent: list[SentLink] = []

    async def _capture(to: str, token: str, base_url: str) -> None:
        sent.append(SentLink(to, token, base_url))

    monkeypatch.setattr(notifications, "send_magic_link", _capture)
    return sent


class QueuedJob(NamedTuple):
    task: str  # Celery task name
    payload: dict  # the task's kwargs, exactly as they would go to the broker


class Jobs(list):
    """Jobs the app queued (`QueuedJob`s), in order. With `run_inline` (the default) each one
    also runs in-process right away, through the real job body (`app.workers.tasks.
    DELIVERIES`) with a `JobTenancy` on the test control plane and registry, so a magic link
    lands in `outbox` before the request returns. Tests of the queueing itself set
    `run_inline = False`."""

    def __init__(self, tenancy: JobTenancy | None) -> None:
        super().__init__()
        self.tenancy = tenancy
        self.run_inline = True

    def of(self, task: str) -> list[dict]:
        return [job.payload for job in self if job.task == task]


@pytest.fixture(autouse=True)
def jobs(monkeypatch) -> Jobs:
    """Replaces the broker in every test (no test ever publishes to Redis). Without a
    tenancy (unit tests) jobs are only recorded; `client` gives it one."""
    queued = Jobs(None)

    async def _enqueue(task, payload) -> None:
        # What the broker would get: JSON. Fails here if a payload isn't serialisable.
        payload = json.loads(json.dumps(payload))
        queued.append(QueuedJob(task.name, payload))
        if queued.run_inline and queued.tenancy is not None:
            await DELIVERIES[task.name](**payload, tenancy=queued.tenancy)

    monkeypatch.setattr(enqueue_module, "_enqueue", _enqueue)
    return queued


@pytest.fixture
async def resolver(control_sessionmaker) -> AsyncIterator[TenantResolver]:
    """The app's resolver, reading the control plane as the read-only `control_app` role."""
    engine = create_async_engine(control_app_url(), poolclass=NullPool)
    yield TenantResolver(async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


@pytest.fixture
async def job_tenancy(registry: RecordingRegistry) -> AsyncIterator[JobTenancy]:
    """How jobs reach their tenant in tests: the control plane as the read-only role, and
    the same recording registry as the app."""
    engine = create_async_engine(control_app_url(), poolclass=NullPool)
    yield JobTenancy(async_sessionmaker(engine, expire_on_commit=False), lambda: registry)
    await engine.dispose()


@pytest.fixture
async def client(
    resolver: TenantResolver,
    registry: RecordingRegistry,
    fake_redis: FakeRedis,
    outbox: list[SentLink],
    jobs: Jobs,
    job_tenancy: JobTenancy,
) -> AsyncIterator[AsyncClient]:
    jobs.tenancy = job_tenancy
    app.dependency_overrides[get_tenant_resolver] = lambda: resolver
    app.dependency_overrides[get_engine_registry] = lambda: registry
    # Like the frontend, the client sends the CSRF header (ADR 0003) on every request. CSRF
    # tests remove it from `client.headers`. Its cookie jar accepts nothing, so a Set-Cookie
    # never leaks into a later request: tests send the session cookie explicitly.
    no_cookies = Cookies(CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])))
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers=CSRF_HEADERS,
        cookies=no_cookies,
    ) as c:
        yield c
    app.dependency_overrides.clear()


class Output(list):
    """Collects lifecycle output lines (`ctx.out`)."""

    def __call__(self, line: str) -> None:
        self.append(line)


@pytest.fixture
def lifecycle_ctx(
    _databases: ProvisionedDatabases, control_sessionmaker
) -> Iterator[LifecycleContext]:
    """Lifecycle context on the test cluster. Tenant databases it creates (names must end in
    'test') are dropped afterwards; control-plane rows go with `control_sessionmaker`."""
    ctx = LifecycleContext(
        control_admin_url=TEST_CONTROL_DATABASE_URL,
        settings=_databases.settings,
        credentials=_databases.credentials,
        admin_url_for=lambda host: _databases.admin_url,
        non_tenant_databases=(_databases.control_db,),
        out=Output(),
        app_env="development",
    )
    yield ctx
    u = make_url(TEST_DATABASE_URL)
    conn = psycopg2.connect(
        host=u.host, port=u.port or 5432, user=u.username, password=u.password, dbname=u.database
    )
    try:
        with conn.cursor() as cur:
            cur.execute(r"SELECT datname FROM pg_database WHERE datname LIKE 'tenant\_%'")
            created = [r[0] for r in cur.fetchall() if r[0] not in TENANT_SLOTS]
            cur.execute(r"SELECT rolname FROM pg_roles WHERE rolname LIKE 'tenant\_%'")
            created += [r[0] for r in cur.fetchall() if r[0] not in TENANT_SLOTS]
    finally:
        conn.close()
    created = tuple(sorted({n for n in created if n.endswith("test")}))
    if created:
        drop_tenant_dbs(created)


def host_for(tenant_id: uuid.UUID) -> str:
    """The hostname `make_tenant` registers for a tenant."""
    return f"t-{tenant_id.hex}.example.test"


class TenantFixture(NamedTuple):
    id: uuid.UUID
    location: Location
    db: AsyncSession  # test-side session on this tenant's own database
    database: TenantDatabase

    @property
    def host(self) -> str:
        return host_for(self.id)


@pytest.fixture
async def make_tenant(
    _databases: ProvisionedDatabases,
    tenant_engines: dict[str, AsyncEngine],
    control_sessionmaker: async_sessionmaker[AsyncSession],
):
    """Register a tenant (database slot A, then B) + hostname in the control plane and
    create one location in its database. Unpacks as `(id, location, db, database)`."""
    free = list(_databases.tenants)
    sessions: list[AsyncSession] = []

    async def _make(name: str = "Tenant", *, status: str = "active") -> TenantFixture:
        if not free:
            raise RuntimeError(f"only {len(TENANT_SLOTS)} tenant databases are provisioned")
        database = free.pop(0)
        async with control_sessionmaker() as control, control.begin():
            control.add(
                Tenant(
                    id=database.tenant_id,
                    slug=f"{name.lower()}-{database.tenant_id.hex[:8]}",
                    name=name,
                    status=status,
                    db_name=database.db_name,
                    db_role=database.db_role,
                )
            )
            await control.flush()
            control.add(
                TenantHostname(hostname=host_for(database.tenant_id), tenant_id=database.tenant_id)
            )
        session = AsyncSession(tenant_engines[database.db_name], expire_on_commit=False)
        sessions.append(session)
        # UTC, so window times in tests are UTC times (P0-5: windows are location-local).
        location = Location(name=f"{name} HQ", timezone="UTC", active=True)
        session.add(location)
        await session.commit()
        return TenantFixture(database.tenant_id, location, session, database)

    yield _make
    for session in sessions:
        await session.close()


@pytest.fixture
def make_user():
    async def _make(
        tenant: TenantFixture,
        *,
        email: str | None = None,
        is_admin: bool = False,
        is_super_admin: bool = False,
    ) -> User:
        user = User(
            email=email or f"{uuid.uuid4().hex[:8]}@example.org",
            name="Test User",
            is_admin=is_admin,
            is_super_admin=is_super_admin,
        )
        tenant.db.add(user)
        await tenant.db.commit()
        return user

    return _make


CSRF_HEADERS = {"X-Requested-With": "XMLHttpRequest"}


def session_for(user_id: uuid.UUID, tenant_id: uuid.UUID, *, age: timedelta = timedelta()) -> str:
    """A session for `user_id` on `tenant_id`, created `age` ago, in the current test's
    FakeRedis (needs the `fake_redis` fixture, which `client` pulls in). Returns its ID."""
    if _active_fake_redis is None:
        raise RuntimeError("session_for needs the fake_redis fixture")
    session_id = secrets.token_urlsafe(32)
    key = sessions.session_key(tenant_id, session_id)
    _active_fake_redis.store[key] = sessions.session_value(user_id, datetime.now(UTC) - age)
    _active_fake_redis.ttls[key] = sessions.SESSION_TTL_SECONDS
    return session_id


def session_cookie(session_id: str) -> str:
    """A `Cookie` header value carrying the session (name as the current settings say)."""
    return f"{get_settings().session_cookie_name}={session_id}"


def auth_header(user: User, tenant: TenantFixture) -> dict[str, str]:
    """Headers for a request as `user` on `tenant`'s host (session cookie + Host)."""
    return {"Cookie": session_cookie(session_for(user.id, tenant.id)), "Host": tenant.host}
