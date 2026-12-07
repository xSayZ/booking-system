"""Control-plane database connection. Tenant data never goes through this engine.

The app only reads the control plane, as the read-only `control_app` role (control-plane
migration c0a3). Writes go through `python -m app.tenancy` with CONTROL_ADMIN_DATABASE_URL.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

# Lookups are cached by the resolver, so a small pool is plenty. Never `echo`: SQL logs carry
# parameters, i.e. personal data.
control_engine = create_async_engine(
    get_settings().control_database_url,
    pool_size=2,
    max_overflow=3,
    pool_pre_ping=True,
    echo=False,
)

ControlSessionLocal = async_sessionmaker(
    control_engine, class_=AsyncSession, expire_on_commit=False
)


class ControlPlaneConfigError(RuntimeError):
    """The app's control-plane connection is privileged. The app refuses to start."""


_PRIVILEGE_CHECK = text(
    "SELECT r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolbypassrls, "
    "has_table_privilege('tenants', 'INSERT, UPDATE, DELETE, TRUNCATE'), "
    "has_table_privilege('tenant_hostnames', 'INSERT, UPDATE, DELETE, TRUNCATE') "
    "FROM pg_roles r WHERE r.rolname = current_user"
)


async def assert_control_role_is_read_only(engine: AsyncEngine = control_engine) -> None:
    """Refuse a CONTROL_DATABASE_URL whose role is privileged or can write the control plane
    (e.g. the admin URL pasted in by mistake): resolving tenants needs SELECT only."""
    async with engine.connect() as conn:
        privileged, writes_tenants, writes_hostnames = (await conn.execute(_PRIVILEGE_CHECK)).one()
    if privileged or writes_tenants or writes_hostnames:
        raise ControlPlaneConfigError(
            "CONTROL_DATABASE_URL must use the read-only control-plane role (control_app), "
            "not a privileged or writing role; the admin URL is for the CLI only"
        )
