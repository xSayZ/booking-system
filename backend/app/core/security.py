import secrets

from passlib.context import CryptContext

# User sessions are server-side (app.core.sessions, ADR 0003); no JWTs are issued.
MAGIC_LINK_EXPIRE_MINUTES = 15

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def generate_magic_token() -> str:
    return secrets.token_urlsafe(32)
