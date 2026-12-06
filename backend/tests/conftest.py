"""Shared test fixtures.

Unit tests need nothing. Tests marked `integration` need a disposable Postgres
database in TEST_DATABASE_URL (CI provides one; locally see CLAUDE.md → Commands).
The schema is created from the SQLAlchemy models and dropped afterwards.
Migrations are validated separately in CI (alembic upgrade + alembic check).
"""

import os
import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

# The app reads DATABASE_URL at import time; point it at the test DB before importing.
if TEST_DATABASE_URL:
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL

from app.core.database import Base, get_db  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Location, User  # noqa: E402


def pytest_collection_modifyitems(config, items):
    if TEST_DATABASE_URL:
        return
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL not set")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def _schema():
    # This fixture DROPS ALL TABLES. Refuse anything that isn't obviously a test database.
    if not (make_url(TEST_DATABASE_URL).database or "").endswith("test"):
        pytest.exit("TEST_DATABASE_URL must name a database ending in 'test'", returncode=2)
    sync_url = TEST_DATABASE_URL.replace("+asyncpg", "+psycopg2")
    engine = create_engine(sync_url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)
    engine.dispose()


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
async def client(db: AsyncSession) -> AsyncIterator[AsyncClient]:
    async def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def make_tenant(db: AsyncSession):
    """Create a tenant (instance) with one location and return (instance_id, location)."""

    async def _make(name: str = "Tenant") -> tuple[uuid.UUID, Location]:
        instance_id = uuid.uuid4()
        location = Location(instance_id=instance_id, name=f"{name} HQ", active=True)
        db.add(location)
        await db.commit()
        return instance_id, location

    return _make


@pytest.fixture
def make_user(db: AsyncSession):
    async def _make(
        instance_id: uuid.UUID, *, is_admin: bool = False, is_super_admin: bool = False
    ) -> User:
        user = User(
            instance_id=instance_id,
            email=f"{uuid.uuid4().hex[:8]}@example.org",
            name="Test User",
            is_admin=is_admin,
            is_super_admin=is_super_admin,
        )
        db.add(user)
        await db.commit()
        return user

    return _make


def auth_header(user: User) -> dict[str, str]:
    token = create_access_token({"user_id": str(user.id), "email": user.email})
    return {"Authorization": f"Bearer {token}"}
