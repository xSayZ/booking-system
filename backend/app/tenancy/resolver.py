"""Tenant resolution from the request's Host header (ADR 0001 §1).

Only the `Host` header is used. `X-Forwarded-Host`, `Forwarded`, bodies, query params and
any other client-controlled input are never consulted. In production the reverse proxy
must pass the original Host through (see ADR 0001, "Deployment").
"""

import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.tenancy.control_db import ControlSessionLocal
from app.tenancy.credentials import TenantDatabase
from app.tenancy.models import Tenant, TenantHostname

CACHE_TTL_SECONDS = 60.0
CACHE_MAX_ENTRIES = 1024  # known tenant hostnames
CACHE_MAX_MISSES = 256  # unknown / suspended hostnames (separate, so they can't evict hits)

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOSTNAME_RE = re.compile(rf"^{_LABEL}(?:\.{_LABEL})*$")


@dataclass(frozen=True, slots=True)
class ResolvedTenant:
    id: uuid.UUID
    slug: str
    hostname: str
    db: TenantDatabase  # where this tenant's data lives (used only by `get_db`)


def normalize_host(raw: str | None) -> str | None:
    """Lowercase, strip the port and a trailing dot. None if it can't be a tenant hostname.

    IP literals (including bracketed IPv6) are never tenant hostnames.
    """
    if not raw:
        return None
    host = raw.strip().lower()
    if host.startswith("["):
        return None
    host, sep, port = host.partition(":")
    if sep and not port.isdigit():
        return None
    if host.endswith("."):
        host = host[:-1]
    if len(host) > 253 or not _HOSTNAME_RE.match(host):
        return None
    if host.rsplit(".", 1)[-1].isdigit():
        return None  # dotted IPv4 (or any all-numeric TLD): never a tenant hostname
    return host


class TenantResolver:
    """Hostname → active tenant, cached in process for a short TTL.

    Unknown hosts and suspended tenants are cached as misses too, so a suspension takes
    effect within one TTL and random Host headers don't hit the control plane every time.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        ttl: float = CACHE_TTL_SECONDS,
        max_entries: int = CACHE_MAX_ENTRIES,
        max_misses: int = CACHE_MAX_MISSES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session_factory = session_factory
        self._ttl = ttl
        self._clock = clock
        # Hits and misses live in separate bounded dicts, so a flood of random Host
        # headers can only churn the miss cache and never evicts real tenants.
        self._hits: dict[str, tuple[float, ResolvedTenant]] = {}
        self._misses: dict[str, float] = {}
        self._max_entries = max_entries
        self._max_misses = max_misses

    async def resolve(self, hostname: str) -> ResolvedTenant | None:
        now = self._clock()
        hit = self._hits.get(hostname)
        if hit is not None and hit[0] > now:
            return hit[1]
        miss_expires = self._misses.get(hostname)
        if miss_expires is not None and miss_expires > now:
            return None
        tenant = await self._lookup(hostname)
        expires = now + self._ttl
        if tenant is None:
            self._hits.pop(hostname, None)
            _bounded_put(self._misses, hostname, expires, self._max_misses, now)
        else:
            self._misses.pop(hostname, None)
            _bounded_put(self._hits, hostname, (expires, tenant), self._max_entries, now)
        return tenant

    def clear(self) -> None:
        self._hits.clear()
        self._misses.clear()

    async def _lookup(self, hostname: str) -> ResolvedTenant | None:
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(Tenant.id, Tenant.slug, Tenant.db_name, Tenant.db_role, Tenant.db_host)
                    .join(TenantHostname, TenantHostname.tenant_id == Tenant.id)
                    .where(TenantHostname.hostname == hostname, Tenant.status == "active")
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


def _expiry(value: float | tuple[float, ResolvedTenant]) -> float:
    return value[0] if isinstance(value, tuple) else value


def _bounded_put(cache: dict, key: str, value, max_size: int, now: float) -> None:
    """Insert, first dropping expired entries and then the oldest ones if at capacity."""
    if key not in cache and len(cache) >= max_size:
        for k in [k for k, v in cache.items() if _expiry(v) <= now]:
            del cache[k]
        while len(cache) >= max_size:
            del cache[next(iter(cache))]  # oldest insertion first
    cache[key] = value


_resolver = TenantResolver(ControlSessionLocal)


def get_tenant_resolver() -> TenantResolver:
    """Dependency so tests can swap in a resolver bound to the test control-plane DB."""
    return _resolver


def _tenant_not_found() -> HTTPException:
    # Same body as FastAPI's unknown-route 404: reveals nothing about which hosts exist.
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


async def get_tenant(
    request: Request, resolver: TenantResolver = Depends(get_tenant_resolver)
) -> ResolvedTenant:
    """The tenant for this request, from the Host header only. 404 if unknown or suspended."""
    hostname = normalize_host(request.headers.get("host"))
    if hostname is None:
        raise _tenant_not_found()
    tenant = await resolver.resolve(hostname)
    if tenant is None:
        raise _tenant_not_found()
    return tenant


def public_base_url(tenant: ResolvedTenant) -> str:
    """Browser-facing base URL for a tenant: BASE_URL's scheme and port + the tenant host.

    The hostname is the resolved (control-plane registered) one, and the port comes from
    configuration, so a crafted Host header can't redirect links anywhere else.
    """
    base = urlsplit(get_settings().base_url)
    scheme = base.scheme or "https"
    port = f":{base.port}" if base.port else ""
    return f"{scheme}://{tenant.hostname}{port}"
