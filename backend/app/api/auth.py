from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel, EmailStr
from app.core.database import get_db
from app.core.security import create_access_token, generate_magic_token
from app.core.redis import redis_client
from app.models.user import User
from app.core.email import send_magic_link
import os

router = APIRouter(prefix="/api/auth", tags=["auth"])

MAGIC_LINK_EXPIRE = 60 * 15  # 15 minutes in seconds
BASE_URL = os.environ.get("BASE_URL", "http://localhost:3000")


class MagicLinkRequest(BaseModel):
    email: EmailStr


class MagicLinkResponse(BaseModel):
    message: str


@router.post("/magic-link", response_model=MagicLinkResponse)
async def request_magic_link(
    payload: MagicLinkRequest,
    db: AsyncSession = Depends(get_db),
):
    # Check if user exists
    result = await db.execute(select(User).where(User.email == payload.email))
    user = result.scalar_one_or_none()

    if not user:
        # Don't reveal whether email exists — always return same response
        return {"message": "If that email exists, a link has been sent"}

    # Generate token and store in Redis
    token = generate_magic_token()
    await redis_client.setex(
        f"magic:{token}",
        MAGIC_LINK_EXPIRE,
        str(user.id)
    )

    await send_magic_link(to=user.email, token=token)

    return {"message": "If that email exists, a link has been sent"}


@router.get("/magic-link/{token}")
async def verify_magic_link(
    token: str,
    db: AsyncSession = Depends(get_db),
):
    # Look up token in Redis
    user_id = await redis_client.get(f"magic:{token}")

    if not user_id:
        raise HTTPException(status_code=400, detail="Invalid or expired link")

    # Delete token — one time use
    await redis_client.delete(f"magic:{token}")

    # Get user
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Issue JWT
    access_token = create_access_token(data={
        "user_id": str(user.id),
        "email": user.email,
    })

    return {"access_token": access_token, "token_type": "bearer"}