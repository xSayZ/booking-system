"""Server-side sessions in an httpOnly cookie (ADR 0003).

The browser holds an opaque random session ID. Redis holds only its SHA-256, under the
tenant's prefix (`t:{tenant_id}:session:{sha256}`, ADR 0001), with the user ID and the
creation time. Sessions end 8 h after login, no matter how active (absolute, not sliding):
the Redis TTL is set once, at creation, and every lookup re-checks `created_at`.

A session is looked up under the tenant resolved from the request's host, so one issued on
tenant A's host doesn't exist on tenant B's. The cookie is host-only (no `Domain`), so the
browser doesn't send it to another tenant's hostname in the first place.
"""

import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import Request, Response

from app.core.config import get_settings
from app.core.redis import redis_client

SESSION_LIFETIME = timedelta(hours=8)
SESSION_TTL_SECONDS = int(SESSION_LIFETIME.total_seconds())
# token_urlsafe(32) is 43 characters. Anything much longer isn't one of ours: don't hash it.
_MAX_SESSION_ID_LENGTH = 128


def session_key(tenant_id: UUID, session_id: str) -> str:
    """Redis key of a session: the tenant's prefix and the SHA-256 of the ID, never the ID."""
    digest = hashlib.sha256(session_id.encode()).hexdigest()
    return f"t:{tenant_id}:session:{digest}"


def session_value(user_id: UUID, created_at: datetime) -> str:
    return json.dumps({"user_id": str(user_id), "created_at": created_at.isoformat()})


async def create_session(tenant_id: UUID, user_id: UUID) -> str:
    """Store a new session and return its ID (for the cookie only; it is never stored)."""
    session_id = secrets.token_urlsafe(32)
    await redis_client.setex(
        session_key(tenant_id, session_id),
        SESSION_TTL_SECONDS,
        session_value(user_id, datetime.now(UTC)),
    )
    return session_id


async def session_user_id(tenant_id: UUID, session_id: str) -> UUID | None:
    """The user of a live session on this tenant, or None. Doesn't extend the session."""
    if not session_id or len(session_id) > _MAX_SESSION_ID_LENGTH:
        return None
    key = session_key(tenant_id, session_id)
    raw = await redis_client.get(key)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
        user_id = UUID(data["user_id"])
        created_at = datetime.fromisoformat(data["created_at"])
    except (ValueError, KeyError, TypeError):
        created_at = None
    # The TTL ends the session too; this also holds if a TTL was lost or changed.
    if (
        created_at is None
        or created_at.tzinfo is None
        or datetime.now(UTC) - created_at >= SESSION_LIFETIME
    ):
        await redis_client.delete(key)
        return None
    return user_id


async def revoke_session(tenant_id: UUID, session_id: str) -> None:
    if session_id and len(session_id) <= _MAX_SESSION_ID_LENGTH:
        await redis_client.delete(session_key(tenant_id, session_id))


def session_id_from(request: Request) -> str | None:
    return request.cookies.get(get_settings().session_cookie_name) or None


def set_session_cookie(response: Response, session_id: str) -> None:
    settings = get_settings()
    response.set_cookie(
        settings.session_cookie_name,
        session_id,
        max_age=SESSION_TTL_SECONDS,
        path="/",
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(response: Response) -> None:
    # Same attributes as when set: browsers ignore a `__Host-` cookie without Secure/Path=/.
    settings = get_settings()
    response.delete_cookie(
        settings.session_cookie_name,
        path="/",
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie_header() -> str:
    """The `Set-Cookie` value that clears the session cookie (for error responses)."""
    response = Response()
    clear_session_cookie(response)
    return response.headers["set-cookie"]
