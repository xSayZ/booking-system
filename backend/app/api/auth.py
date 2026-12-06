from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.email import send_magic_link
from app.core.redis import redis_client
from app.core.security import create_access_token, generate_magic_token
from app.models.user import User
from app.tenancy.resolver import ResolvedTenant, get_tenant, public_base_url

router = APIRouter(prefix="/api/auth", tags=["auth"])

MAGIC_LINK_EXPIRE = 60 * 15  # 15 minutes in seconds
GENERIC_RESPONSE = {"message": "If that email exists, a link has been sent"}


def magic_link_key(tenant_id: UUID, token: str) -> str:
    """Redis key for a magic-link token, scoped to the tenant it was issued on (ADR 0001)."""
    return f"t:{tenant_id}:magic:{token}"


class MagicLinkRequest(BaseModel):
    email: EmailStr


class MagicLinkResponse(BaseModel):
    message: str


@router.post("/magic-link", response_model=MagicLinkResponse)
async def request_magic_link(
    payload: MagicLinkRequest,
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
):
    # The same email may exist in several tenants: only this host's tenant counts.
    result = await db.execute(
        select(User).where(User.email == payload.email, User.instance_id == tenant.id)
    )
    user = result.scalar_one_or_none()

    if not user:
        # Don't reveal whether email exists — always return same response
        return GENERIC_RESPONSE

    token = generate_magic_token()
    await redis_client.setex(magic_link_key(tenant.id, token), MAGIC_LINK_EXPIRE, str(user.id))

    await send_magic_link(to=user.email, token=token, base_url=public_base_url(tenant))

    return GENERIC_RESPONSE


@router.get("/magic-link/{token}")
async def verify_magic_link(
    token: str,
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
):
    # Atomic read + delete: one-time use. A token issued on another tenant's host
    # lives under that tenant's prefix and is simply not found here.
    user_id = await redis_client.getdel(magic_link_key(tenant.id, token))

    if not user_id:
        raise HTTPException(status_code=400, detail="Invalid or expired link")

    result = await db.execute(
        select(User).where(User.id == UUID(user_id), User.instance_id == tenant.id)
    )
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(status_code=400, detail="Invalid or expired link")

    access_token = create_access_token(user_id=user.id, tenant_id=tenant.id)

    return {"access_token": access_token, "token_type": "bearer"}
