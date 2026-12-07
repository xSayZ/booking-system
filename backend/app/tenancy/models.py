"""Control-plane models. Separate metadata from the tenant schema (`app.core.database.Base`).

No tenant staff PII here: only tenant identity, status, hostnames and where the tenant's
database lives. No credentials either: passwords come from `TenantCredentials` (ADR 0001 §4).
"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# `provisioning`: being created by `python -m app.tenancy create`; never served (only
# `active` tenants resolve). `create` flips it to `active` once everything is in place.
TENANT_STATUSES = ("provisioning", "active", "suspended")

# Database and role names are used as SQL identifiers when provisioning (quoted, but still):
# plain lowercase Postgres identifiers only, enforced by a check constraint too.
PG_IDENTIFIER_PATTERN = "^[a-z_][a-z0-9_]{0,62}$"


class ControlBase(DeclarativeBase):
    pass


class Tenant(ControlBase):
    __tablename__ = "tenants"
    __table_args__ = (
        # A check constraint, not a Postgres enum: adding a status later is a plain
        # expand migration, and there is no enum type to drop on downgrade.
        CheckConstraint(
            "status IN ('provisioning', 'active', 'suspended')", name="ck_tenants_status"
        ),
        CheckConstraint(f"db_name ~ '{PG_IDENTIFIER_PATTERN}'", name="ck_tenants_db_name"),
        CheckConstraint(f"db_role ~ '{PG_IDENTIFIER_PATTERN}'", name="ck_tenants_db_role"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    slug: Mapped[str] = mapped_column(String(63), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # The tenant's own database and login role (ADR 0001 §4-5). The password is derived by
    # `TenantCredentials`, never stored here.
    db_name: Mapped[str] = mapped_column(String(63), unique=True, nullable=False)
    db_role: Mapped[str] = mapped_column(String(63), unique=True, nullable=False)
    # NULL = the default cluster (TENANT_DB_HOST). Set to move a tenant to its own cluster.
    db_host: Mapped[str | None] = mapped_column(String(253), nullable=True)


class TenantHostname(ControlBase):
    __tablename__ = "tenant_hostnames"
    __table_args__ = (
        CheckConstraint(
            "hostname = lower(hostname) AND position(':' in hostname) = 0",
            name="ck_tenant_hostnames_normalized",
        ),
    )

    # Lowercase, no port (see `normalize_host`). The primary key makes it unique.
    hostname: Mapped[str] = mapped_column(String(253), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
