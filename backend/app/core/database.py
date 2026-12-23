"""Tenant data access (ADR 0001 §3).

There is no shared engine for tenant data. A session comes only from `get_db`, which depends
on `get_tenant` (resolved from the Host header) and uses that tenant's engine from the
registry, so a session without a resolved tenant is impossible.
"""

from collections.abc import AsyncIterator

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase

from app.tenancy.registry import TenantEngineRegistry, get_engine_registry
from app.tenancy.resolver import ResolvedTenant, get_tenant


class Base(DeclarativeBase):
    pass


async def get_db(
    tenant: ResolvedTenant = Depends(get_tenant),
    registry: TenantEngineRegistry = Depends(get_engine_registry),
) -> AsyncIterator[AsyncSession]:
    engine = await registry.engine_for(tenant.db)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
