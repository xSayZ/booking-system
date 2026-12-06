"""Control-plane database connection. Tenant data never goes through this engine."""

import os

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

CONTROL_DATABASE_URL = os.environ.get(
    "CONTROL_DATABASE_URL", "postgresql+asyncpg://booking:booking@db:5432/booking_control"
)

# Lookups are cached by the resolver, so a small pool is plenty.
control_engine = create_async_engine(
    CONTROL_DATABASE_URL, pool_size=2, max_overflow=3, pool_pre_ping=True
)

ControlSessionLocal = async_sessionmaker(
    control_engine, class_=AsyncSession, expire_on_commit=False
)
