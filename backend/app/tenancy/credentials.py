"""Where tenant databases live and how to log in to them (ADR 0001 §4-5).

The control plane stores each tenant's database name, role and optional host, never a
password. Passwords come from a `TenantCredentials` implementation. The default derives them
from one master secret: HMAC-SHA256(TENANT_DB_MASTER_SECRET, tenant_id), hex. Nothing secret is
stored per tenant, and rotating means changing the master secret and re-setting every role's
password (re-run provisioning). A real secret store can replace it behind the same interface.
"""

import hashlib
import hmac
import uuid
from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy.engine import URL

from app.core.config import (
    KNOWN_DEV_SECRETS,
    MIN_SECRET_BYTES,
    ConfigError,
    Settings,
    get_settings,
)

MIN_MASTER_SECRET_BYTES = MIN_SECRET_BYTES


class TenantConfigError(ConfigError):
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


def load_tenant_db_settings(settings: Settings | None = None) -> TenantDbSettings:
    """Tenant DB settings from `Settings`. Raises `TenantConfigError` if unsafe: a short
    master secret anywhere, or a development default outside APP_ENV=development."""
    settings = get_settings() if settings is None else settings
    secret = settings.tenant_db_master_secret
    if len(secret.encode()) < MIN_MASTER_SECRET_BYTES:
        raise TenantConfigError(
            f"TENANT_DB_MASTER_SECRET must be set to at least {MIN_MASTER_SECRET_BYTES} bytes"
        )
    if settings.is_production and secret in KNOWN_DEV_SECRETS:
        raise TenantConfigError("TENANT_DB_MASTER_SECRET is a development default")
    return TenantDbSettings(
        host=settings.tenant_db_host,
        port=settings.tenant_db_port,
        max_engines=settings.tenant_db_max_engines,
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
