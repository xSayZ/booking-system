"""Fixed-window rate limits in Redis (ADR 0003).

Keys carry the tenant ID (ADR 0001) and only a keyed hash of the limited value: no email
address or IP address is ever part of a Redis key (or a log line).
"""

import hashlib
import hmac
from uuid import UUID

from fastapi import HTTPException, Request, status

from app.core.config import get_settings
from app.core.redis import redis_client


def pseudonymise(tenant_id: UUID, value: str) -> str:
    """HMAC-SHA256(SECRET_KEY, tenant + value). Keyed, so the hash of a known address can't
    be computed without the key; per tenant, so keys can't be linked across tenants."""
    message = f"{tenant_id}:{value}".encode()
    return hmac.new(get_settings().signing_key.encode(), message, hashlib.sha256).hexdigest()


def client_ip(request: Request) -> str:
    """The client's IP. X-Forwarded-For is ignored unless TRUSTED_PROXY_HOPS > 0; then the
    N-th entry from the right is used (what the outermost trusted proxy saw), so entries a
    client prepends itself are never used."""
    hops = get_settings().trusted_proxy_hops
    if hops:
        forwarded = ",".join(request.headers.getlist("x-forwarded-for"))
        entries = [e.strip() for e in forwarded.split(",") if e.strip()]
        if len(entries) >= hops:
            return entries[-hops]
    return request.client.host if request.client else "unknown"


async def _hit(key: str, limit: int, window: int) -> int:
    """Count one hit. Returns the seconds until the window resets if over `limit`, else 0."""
    count = await redis_client.incr(key)
    ttl = await redis_client.ttl(key)
    if ttl < 0:  # first hit of a window (or a key that lost its TTL): start the window
        await redis_client.expire(key, window)
        ttl = window
    return ttl if count > limit else 0


async def limit_magic_link_requests(request: Request, tenant_id: UUID, email: str) -> None:
    """Raise 429 (with Retry-After) once this client IP or this email address has asked for
    too many magic links on this tenant. Runs before the user lookup, so known and unknown
    addresses are limited alike."""
    settings = get_settings()
    window = settings.magic_link_rate_window_seconds
    prefix = f"t:{tenant_id}:ratelimit:magic-link"
    ip_key = f"{prefix}:ip:{pseudonymise(tenant_id, client_ip(request))}"
    email_key = f"{prefix}:email:{pseudonymise(tenant_id, email.strip().lower())}"
    retry_after = max(
        await _hit(ip_key, settings.magic_link_rate_per_ip, window),
        await _hit(email_key, settings.magic_link_rate_per_email, window),
    )
    if retry_after:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests",
            headers={"Retry-After": str(retry_after)},
        )
