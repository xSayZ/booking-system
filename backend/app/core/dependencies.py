from collections.abc import Awaitable, Callable
from functools import cache
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import decode_access_token
from app.models.user import User
from app.tenancy.resolver import ResolvedTenant, get_tenant

bearer_scheme = HTTPBearer()

Role = Literal["user", "admin", "super_admin"]

# Role hierarchy (ADR 0002): a higher rank satisfies every lower role.
_ROLE_RANK: dict[str, int] = {"user": 0, "admin": 1, "super_admin": 2}


def _invalid_token() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token",
    )


async def get_current_user(
    # Declared first: an unknown or suspended host is a 404 before any auth check.
    tenant: ResolvedTenant = Depends(get_tenant),
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    payload = decode_access_token(credentials.credentials)

    # Tokens are bound to the tenant they were issued on (ADR 0001 §2).
    if not payload or payload.get("tid") != str(tenant.id):
        raise _invalid_token()

    try:
        user_id = UUID(str(payload.get("user_id")))
    except ValueError:
        raise _invalid_token() from None

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    # Defence in depth: the user row must also belong to the resolved tenant.
    if not user or user.instance_id != tenant.id:
        raise _invalid_token()

    return user


def _user_rank(user: User) -> int:
    if user.is_super_admin:
        return _ROLE_RANK["super_admin"]
    if user.is_admin:
        return _ROLE_RANK["admin"]
    return _ROLE_RANK["user"]


def has_role(user: User, role: Role) -> bool:
    """True if `user` holds `role` or a more privileged one."""
    if role not in _ROLE_RANK:
        raise ValueError(f"Unknown role: {role!r}")
    return _user_rank(user) >= _ROLE_RANK[role]


@cache
def require_role(role: Role) -> Callable[..., Awaitable[User]]:
    """Dependency factory: returns the current user, or raises 403 if they lack `role`.

    Unauthenticated requests are rejected earlier by `get_current_user` (401/403).
    Cached so every route shares one dependency callable per role.
    """
    if role not in _ROLE_RANK:
        raise ValueError(f"Unknown role: {role!r}")

    async def _require_role(current_user: User = Depends(get_current_user)) -> User:
        if not has_role(current_user, role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            )
        return current_user

    _require_role.required_role = role  # type: ignore[attr-defined]  # read by route tests
    _require_role.__name__ = f"require_role_{role}"
    return _require_role
