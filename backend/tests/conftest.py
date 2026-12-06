"""Shared test fixtures.

Unit tests need nothing. Tests marked `integration` need two disposable Postgres databases:
TEST_DATABASE_URL (tenant data) and TEST_CONTROL_DATABASE_URL (control plane, ADR 0001).
CI provides both; locally see CLAUDE.md → Commands. Schemas are created from the
SQLAlchemy models and dropped afterwards. Migrations are validated separately in CI
(alembic upgrade + alembic check, for both histories).

Requests reach a tenant through its Host header, as in production: `make_tenant` registers
`host_for(tenant_id)` in the control plane, and `auth_header(user)` sends that Host.
"""

import os
import uuid
from collections.abc import AsyncIterator
from typing import NamedTuple

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
TEST_CONTROL_DATABASE_URL = os.environ.get("TEST_CONTROL_DATABASE_URL")

# The app reads DATABASE_URL / CONTROL_DATABASE_URL at import time; point them at the
# test DBs before importing.
if TEST_DATABASE_URL:
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL
if TEST_CONTROL_DATABASE_URL:
    os.environ["CONTROL_DATABASE_URL"] = TEST_CONTROL_DATABASE_URL

from app.api import auth as auth_api  # noqa: E402
from app.api import bookings as bookings_api  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Location, User  # noqa: E402
from app.tenancy.models import ControlBase, Tenant, TenantHostname  # noqa: E402
from app.tenancy.resolver import TenantResolver, get_tenant_resolver  # noqa: E402


def pytest_collection_modifyitems(config, items):
    if TEST_DATABASE_URL:
        return
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL not set")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


def _require_test_db(url: str | None, var: str) -> str:
    # The schema fixture DROPS ALL TABLES. Refuse anything that isn't obviously a test DB.
    if not url:
        pytest.exit(f"{var} must be set for integration tests", returncode=2)
    if not (make_url(url).database or "").endswith("test"):
        pytest.exit(f"{var} must name a database ending in 'test'", returncode=2)
    return url


def _recreate(url: str, metadata) -> None:
    engine = create_engine(url.replace("+asyncpg", "+psycopg2"))
    metadata.drop_all(engine)
    metadata.create_all(engine)
    engine.dispose()


def _drop(url: str, metadata) -> None:
    engine = create_engine(url.replace("+asyncpg", "+psycopg2"))
    metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture(scope="session")
def _schema():
    data_url = _require_test_db(TEST_DATABASE_URL, "TEST_DATABASE_URL")
    control_url = _require_test_db(TEST_CONTROL_DATABASE_URL, "TEST_CONTROL_DATABASE_URL")
    if make_url(data_url).set(drivername="x") == make_url(control_url).set(drivername="x"):
        pytest.exit("TEST_CONTROL_DATABASE_URL must differ from TEST_DATABASE_URL", returncode=2)
    _recreate(data_url, Base.metadata)
    _recreate(control_url, ControlBase.metadata)
    yield
    _drop(data_url, Base.metadata)
    _drop(control_url, ControlBase.metadata)


@pytest.fixture
async def db(_schema) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    # Clean all rows between tests so each test starts from an empty database.
    async with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            await conn.execute(table.delete())
    await engine.dispose()


@pytest.fixture
async def control_sessionmaker(_schema) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(TEST_CONTROL_DATABASE_URL, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        for table in reversed(ControlBase.metadata.sorted_tables):
            await conn.execute(table.delete())
    await engine.dispose()


class _NullLock:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeRedis:
    """The few Redis calls the app makes, in memory. Records lock keys for assertions."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.lock_keys: list[str] = []

    async def setex(self, key: str, ttl: int, value: str) -> None:
        self.store[key] = value

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def getdel(self, key: str) -> str | None:
        return self.store.pop(key, None)

    async def delete(self, *keys: str) -> int:
        return sum(self.store.pop(k, None) is not None for k in keys)

    def lock(self, key: str, timeout: float | None = None) -> _NullLock:
        self.lock_keys.append(key)
        return _NullLock()


@pytest.fixture
def fake_redis(monkeypatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(auth_api, "redis_client", fake)
    monkeypatch.setattr(bookings_api, "redis_client", fake)
    return fake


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

    monkeypatch.setattr(auth_api, "send_magic_link", _capture)
    return sent


@pytest.fixture
async def client(
    db: AsyncSession,
    control_sessionmaker: async_sessionmaker[AsyncSession],
    fake_redis: FakeRedis,
    outbox: list[SentLink],
) -> AsyncIterator[AsyncClient]:
    async def _override_db():
        yield db

    resolver = TenantResolver(control_sessionmaker)
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_tenant_resolver] = lambda: resolver
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


def host_for(tenant_id: uuid.UUID) -> str:
    """The hostname `make_tenant` registers for a tenant."""
    return f"t-{tenant_id.hex}.example.test"


class TenantFixture(NamedTuple):
    id: uuid.UUID
    location: Location

    @property
    def host(self) -> str:
        return host_for(self.id)


@pytest.fixture
def make_tenant(db: AsyncSession, control_sessionmaker: async_sessionmaker[AsyncSession]):
    """Register a tenant + hostname in the control plane and create one location for it.

    Unpacks as `(tenant_id, location)`; `.host` is its hostname. In P0-2a the tenant id is
    the `instance_id` on the (shared) data tables.
    """

    async def _make(name: str = "Tenant", *, status: str = "active") -> TenantFixture:
        tenant_id = uuid.uuid4()
        async with control_sessionmaker() as control, control.begin():
            slug = f"{name.lower()}-{tenant_id.hex[:8]}"
            control.add(Tenant(id=tenant_id, slug=slug, name=name, status=status))
            await control.flush()
            control.add(TenantHostname(hostname=host_for(tenant_id), tenant_id=tenant_id))
        location = Location(instance_id=tenant_id, name=f"{name} HQ", active=True)
        db.add(location)
        await db.commit()
        return TenantFixture(tenant_id, location)

    return _make


@pytest.fixture
def make_user(db: AsyncSession):
    async def _make(
        instance_id: uuid.UUID,
        *,
        email: str | None = None,
        is_admin: bool = False,
        is_super_admin: bool = False,
    ) -> User:
        user = User(
            instance_id=instance_id,
            email=email or f"{uuid.uuid4().hex[:8]}@example.org",
            name="Test User",
            is_admin=is_admin,
            is_super_admin=is_super_admin,
        )
        db.add(user)
        await db.commit()
        return user

    return _make


def token_for(user_id: uuid.UUID, tenant_id: uuid.UUID) -> str:
    return create_access_token(user_id=user_id, tenant_id=tenant_id)


def auth_header(user: User) -> dict[str, str]:
    """Headers for a request as `user` on their own tenant's host (token + Host)."""
    return {
        "Authorization": f"Bearer {token_for(user.id, user.instance_id)}",
        "Host": host_for(user.instance_id),
    }
