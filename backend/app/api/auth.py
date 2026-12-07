from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.users import user_profile
from app.core.database import get_db
from app.core.dependencies import require_role
from app.core.rate_limit import limit_magic_link_requests
from app.core.redis import redis_client
from app.core.security import magic_link_key
from app.core.sessions import (
    clear_session_cookie,
    create_session,
    revoke_session,
    session_id_from,
    set_session_cookie,
)
from app.models.user import User
from app.tenancy.resolver import ResolvedTenant, get_tenant
from app.workers.enqueue import enqueue_magic_link

router = APIRouter(prefix="/api/auth", tags=["auth"])

GENERIC_RESPONSE = {"message": "If that email exists, a link has been sent"}


class MagicLinkRequest(BaseModel):
    email: EmailStr


class MagicLinkResponse(BaseModel):
    message: str


class MagicLinkExchange(BaseModel):
    # generate_magic_token() is 43 characters; the cap only bounds the Redis key.
    token: str = Field(min_length=1, max_length=128)


@router.post("/magic-link", response_model=MagicLinkResponse)
async def request_magic_link(
    payload: MagicLinkRequest,
    request: Request,
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
):
    # Before the lookup, so known and unknown addresses are limited alike (429).
    await limit_magic_link_requests(request, tenant.id, payload.email)

    # `db` is this host's tenant database: the same email in another tenant is never seen.
    result = await db.execute(select(User).where(User.email == payload.email))
    user = result.scalar_one_or_none()

    # Known or not, queue the job and return: the worker issues the token and sends the
    # mail (ADR 0004), so the response neither waits for SMTP nor differs in timing or
    # content for an unknown address (its job, with no user, does nothing).
    await enqueue_magic_link(tenant, user.id if user else None)
    return GENERIC_RESPONSE


@router.post("/magic-link/exchange")
async def verify_magic_link(
    payload: MagicLinkExchange,
    request: Request,
    response: Response,
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
):
    """Exchange a magic-link token for a session cookie (ADR 0003). Returns the user.

    A POST with the token in the body, never a GET: SameSite=Lax cookies ride along on
    top-level GET navigations and the CSRF check skips GET, so a GET exchange would allow
    login CSRF (signing a victim in as the attacker). As a POST it needs X-Requested-With.
    """
    # Atomic read + delete: one-time use. A token issued on another tenant's host
    # lives under that tenant's prefix and is simply not found here.
    user_id = await redis_client.getdel(magic_link_key(tenant.id, payload.token))

    if not user_id:
        raise HTTPException(status_code=400, detail="Invalid or expired link")

    result = await db.execute(select(User).where(User.id == UUID(user_id)))
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(status_code=400, detail="Invalid or expired link")

    # A browser that was already signed in drops its old session: one per login.
    if previous := session_id_from(request):
        await revoke_session(tenant.id, previous)
    set_session_cookie(response, await create_session(tenant.id, user.id))

    return user_profile(user)


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    tenant: ResolvedTenant = Depends(get_tenant),
    _user: User = Depends(require_role("user")),
) -> Response:
    """Revoke this browser's session in Redis and clear its cookie."""
    if session_id := session_id_from(request):
        await revoke_session(tenant.id, session_id)
    response = Response(status_code=204)
    clear_session_cookie(response)
    return response
