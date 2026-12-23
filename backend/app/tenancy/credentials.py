"""Where tenant databases live and how to log in to them (ADR 0001 §4-5).

The control plane stores each tenant's database name, role and optional host, never a
password. Passwords come from a `TenantCredentials` implementation. The default derives them
from one master secret: HMAC-SHA256(TENANT_DB_MASTER_SECRET, tenant_id), hex. Nothing secret is
stored per tenant, and rotating means changing the master secret and re-setting every role's
password (re-run provisioning). A real secret store can replace it behind the same interface.
"""

import hashlib
import hmac
import os
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy.engine import URL

MIN_MASTER_SECRET_BYTES = 32
DEFAULT_MAX_ENGINES = 50


class TenantConfigError(RuntimeError):
    """Tenant database configuration is missing or unsafe. The app refuses to start."""


class TenantCredentials(Protocol):
    def password_for(self, tenant_id: uuid.UUID) -> str: ...


class HmacTenantCredentials:
    """Per-tenant DB password = HMAC-SHA256(master secret, str(tenant_id)), hex."""

    def __init__(self, master_secret: str) -> None:
        secret = master_secret.encode()
        if len(secret) < MIN_MASTER_SECRET_BYTES:
            raise TenantConfigError(
                f"TENANT_DB_MASTER_SECRET must be at least {MIN_MASTER_SECRET_BYTES} bytes"
            )
        self._secret = secret

    def password_for(self, tenant_id: uuid.UUID) -> str:
        return hmac.new(self._secret, str(tenant_id).encode(), hashlib.sha256).hexdigest()

    def __repr__(self) -> str:
        return "HmacTenantCredentials(<secret>)"


@dataclass(frozen=True, slots=True)
class TenantDbSettings:
    host: str
    port: int
    max_engines: int
    master_secret: str = field(repr=False)


def load_tenant_db_settings(env: Mapping[str, str] | None = None) -> TenantDbSettings:
    """Read tenant DB settings from the environment. Raises `TenantConfigError` if unsafe."""
    env = os.environ if env is None else env
    secret = env.get("TENANT_DB_MASTER_SECRET", "")
    if len(secret.encode()) < MIN_MASTER_SECRET_BYTES:
        raise TenantConfigError(
            f"TENANT_DB_MASTER_SECRET must be set to at least {MIN_MASTER_SECRET_BYTES} bytes"
        )
    try:
        port = int(env.get("TENANT_DB_PORT", "5432"))
        max_engines = int(env.get("TENANT_DB_MAX_ENGINES", str(DEFAULT_MAX_ENGINES)))
    except ValueError as exc:
        raise TenantConfigError(
            "TENANT_DB_PORT and TENANT_DB_MAX_ENGINES must be integers"
        ) from exc
    if max_engines < 1:
        raise TenantConfigError("TENANT_DB_MAX_ENGINES must be at least 1")
    return TenantDbSettings(
        host=env.get("TENANT_DB_HOST", "db"),
        port=port,
        max_engines=max_engines,
        master_secret=secret,
    )


@dataclass(frozen=True, slots=True)
class TenantDatabase:
    """Where one tenant's data lives (from the control plane)."""

    tenant_id: uuid.UUID
    db_name: str
    db_role: str
    db_host: str | None = None


def tenant_db_url(
    db: TenantDatabase,
    settings: TenantDbSettings,
    credentials: TenantCredentials,
    *,
    drivername: str = "postgresql+asyncpg",
) -> URL:
    """Connection URL for a tenant's own role on its own database."""
    return URL.create(
        drivername,
        username=db.db_role,
        password=credentials.password_for(db.tenant_id),
        host=db.db_host or settings.host,
        port=settings.port,
        database=db.db_name,
    )
