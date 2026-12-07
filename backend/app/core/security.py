import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from passlib.context import CryptContext

from app.core.config import get_settings

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 7 days
MAGIC_LINK_EXPIRE_MINUTES = 15

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def create_access_token(*, user_id: UUID, tenant_id: UUID) -> str:
    """JWT bound to one tenant (ADR 0001 §2). Carries IDs only, no personal data."""
    expire = datetime.now(UTC) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {"user_id": str(user_id), "tid": str(tenant_id), "exp": expire}
    return jwt.encode(payload, get_settings().jwt_secret, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict | None:
    try:
        # Signature, algorithm allow-list and `exp` (no leeway) are verified, as with python-jose.
        return jwt.decode(token, get_settings().jwt_secret, algorithms=[ALGORITHM])
    except jwt.InvalidTokenError:
        return None


def generate_magic_token() -> str:
    return secrets.token_urlsafe(32)
