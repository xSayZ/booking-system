"""Per-tenant engine registry (ADR 0001 §3, §6).

The only place the app creates engines for tenant data. Engines are created lazily on a
tenant's first request, with a small pool, and kept in an LRU capped at `max_engines`; the
least recently used engine is disposed when the cap is exceeded.
"""

import asyncio
import uuid
from collections import OrderedDict
from collections.abc import Callable

from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.tenancy.credentials import (
    HmacTenantCredentials,
    TenantCredentials,
    TenantDatabase,
    TenantDbSettings,
    load_tenant_db_settings,
    tenant_db_url,
)

POOL_SIZE = 2
MAX_OVERFLOW = 3


def _default_engine_factory(url: URL) -> AsyncEngine:
    # Never `echo`: SQL logs carry parameters, i.e. personal data.
    return create_async_engine(
        url, pool_size=POOL_SIZE, max_overflow=MAX_OVERFLOW, pool_pre_ping=True, echo=False
    )


class TenantEngineRegistry:
    def __init__(
        self,
        settings: TenantDbSettings,
        credentials: TenantCredentials,
        *,
        engine_factory: Callable[[URL], AsyncEngine] = _default_engine_factory,
    ) -> None:
        self._settings = settings
        self._credentials = credentials
        self._engine_factory = engine_factory
        self._max_engines = settings.max_engines
        # tenant id -> (url, engine), least recently used first.
        self._engines: OrderedDict[uuid.UUID, tuple[URL, AsyncEngine]] = OrderedDict()
        self._lock = asyncio.Lock()

    def url_for(self, db: TenantDatabase) -> URL:
        return tenant_db_url(db, self._settings, self._credentials)

    def open_tenant_ids(self) -> list[uuid.UUID]:
        """Tenants with an open engine, least recently used first (for tests and metrics)."""
        return list(self._engines)

    async def engine_for(self, db: TenantDatabase) -> AsyncEngine:
        url = self.url_for(db)
        entry = self._engines.get(db.tenant_id)
        if entry is not None and entry[0] == url:
            self._engines.move_to_end(db.tenant_id)
            return entry[1]

        evicted: list[AsyncEngine] = []
        async with self._lock:
            # Re-check: a concurrent first request may have created it while we waited.
            entry = self._engines.get(db.tenant_id)
            if entry is not None and entry[0] == url:
                self._engines.move_to_end(db.tenant_id)
                return entry[1]
            if entry is not None:
                # The tenant moved (host, name or role changed): replace its engine.
                evicted.append(self._engines.pop(db.tenant_id)[1])
            engine = self._engine_factory(url)
            self._engines[db.tenant_id] = (url, engine)
            while len(self._engines) > self._max_engines:
                _, (_, old) = self._engines.popitem(last=False)
                evicted.append(old)
        # Checked-out connections of an evicted engine finish normally and are closed when
        # returned; dispose() only closes the idle ones now.
        for old in evicted:
            await old.dispose()
        return engine

    async def dispose_all(self) -> None:
        async with self._lock:
            engines = [engine for _, engine in self._engines.values()]
            self._engines.clear()
        for engine in engines:
            await engine.dispose()


_registry: TenantEngineRegistry | None = None


def get_engine_registry() -> TenantEngineRegistry:
    """The process-wide registry, built from the environment on first use.

    Raises `TenantConfigError` if TENANT_DB_MASTER_SECRET is missing or weak; the app calls
    this at startup so it refuses to boot. Also a dependency, so tests can swap it.
    """
    global _registry
    if _registry is None:
        settings = load_tenant_db_settings()
        _registry = TenantEngineRegistry(settings, HmacTenantCredentials(settings.master_secret))
    return _registry


async def dispose_engine_registry() -> None:
    global _registry
    if _registry is not None:
        await _registry.dispose_all()
        _registry = None
