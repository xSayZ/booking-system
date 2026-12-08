from collections.abc import Awaitable, Callable
from functools import cache
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.sessions import clear_session_cookie_header, session_id_from, session_user_id
from app.models.user import User
from app.tenancy.resolver import ResolvedTenant, get_tenant

Role = Literal["user", "admin", "super_admin"]

# Role hierarchy (ADR 0002): a higher rank satisfies every lower role.
_ROLE_RANK: dict[str, int] = {"user": 0, "admin": 1, "super_admin": 2}


def _not_authenticated(*, clear_cookie: bool) -> HTTPException:
    # A cookie that names no live session is cleared, so the browser stops sending it.
    headers = {"Set-Cookie": clear_session_cookie_header()} if clear_cookie else None
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers=headers,
    )


async def get_current_user(
    request: Request,
    # Declared first: an unknown or suspended host is a 404 before any auth check.
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
) -> User:
    """The user of the request's session cookie (ADR 0003). Only the cookie counts: an
    `Authorization` header is ignored."""
    session_id = session_id_from(request)
    if not session_id:
        raise _not_authenticated(clear_cookie=False)

    # Looked up under the resolved tenant's prefix: a session issued on another tenant's
    # host doesn't exist here (ADR 0001 §2).
    user_id: UUID | None = await session_user_id(tenant.id, session_id)
    if user_id is None:
        raise _not_authenticated(clear_cookie=True)

    # `db` is the resolved tenant's own database, so a user found here is this tenant's.
    # A user deleted since login loses access on the next request.
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise _not_authenticated(clear_cookie=True)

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

    Unauthenticated requests are rejected earlier by `get_current_user` (401).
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
