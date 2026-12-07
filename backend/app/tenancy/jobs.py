"""How background jobs reach their tenant (ADR 0004).

A request gets its tenant from the Host header and its session from `get_db`. A job has no
request: its payload carries `tenant_id` (and the hostname the request came in on, for links
in emails), set by the app from the *resolved* tenant, never from client input. The job
looks the pair up in the control plane (the tenant must be active and the hostname must
still be one of its own) and gets its session from the same engine registry as `get_db`.
"""

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.tenancy.control_db import (
    ControlSessionLocal,
    assert_control_role_is_read_only,
    control_engine,
)
from app.tenancy.credentials import TenantDatabase
from app.tenancy.models import Tenant, TenantHostname
from app.tenancy.registry import TenantEngineRegistry, get_engine_registry
from app.tenancy.resolver import ResolvedTenant


class JobTenancy:
    """Control-plane lookup by tenant ID + a session on that tenant's own database."""

    def __init__(
        self,
        control_sessions: async_sessionmaker[AsyncSession],
        registry: Callable[[], TenantEngineRegistry],
    ) -> None:
        self._control_sessions = control_sessions
        self._registry = registry

    async def resolve(self, tenant_id: uuid.UUID, hostname: str) -> ResolvedTenant | None:
        """The active tenant `tenant_id`, if `hostname` is (still) one of its hostnames.
        None if it was suspended, dropped or lost that hostname since the job was queued."""
        async with self._control_sessions() as session:
            row = (
                await session.execute(
                    select(Tenant.id, Tenant.slug, Tenant.db_name, Tenant.db_role, Tenant.db_host)
                    .join(TenantHostname, TenantHostname.tenant_id == Tenant.id)
                    .where(
                        Tenant.id == tenant_id,
                        Tenant.status == "active",
                        TenantHostname.hostname == hostname,
                    )
                )
            ).one_or_none()
        if row is None:
            return None
        return ResolvedTenant(
            id=row.id,
            slug=row.slug,
            hostname=hostname,
            db=TenantDatabase(
                tenant_id=row.id, db_name=row.db_name, db_role=row.db_role, db_host=row.db_host
            ),
        )

    @asynccontextmanager
    async def session(self, tenant: ResolvedTenant) -> AsyncIterator[AsyncSession]:
        """A session on `tenant`'s database, from the registry (like `get_db`)."""
        engine = await self._registry().engine_for(tenant.db)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session


_default = JobTenancy(ControlSessionLocal, get_engine_registry)


def get_job_tenancy() -> JobTenancy:
    return _default


async def check_worker_startup() -> None:
    """The worker's version of the app's startup checks: refuse a weak master secret
    (`TenantConfigError`) or a privileged control-plane role. Runs in the worker's main
    process before it forks, so the control-plane pool is emptied afterwards: connections
    must not be shared with the forked children."""
    get_engine_registry()
    try:
        await assert_control_role_is_read_only()
    finally:
        await control_engine.dispose()
