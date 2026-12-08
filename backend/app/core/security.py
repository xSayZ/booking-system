import secrets
from uuid import UUID

from passlib.context import CryptContext

# User sessions are server-side (app.core.sessions, ADR 0003); no JWTs are issued.
MAGIC_LINK_EXPIRE_MINUTES = 15
MAGIC_LINK_EXPIRE = MAGIC_LINK_EXPIRE_MINUTES * 60  # seconds (Redis TTL)

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def generate_magic_token() -> str:
    return secrets.token_urlsafe(32)


def magic_link_key(tenant_id: UUID, token: str) -> str:
    """Redis key for a magic-link token, scoped to the tenant it was issued on (ADR 0001)."""
    return f"t:{tenant_id}:magic:{token}"
