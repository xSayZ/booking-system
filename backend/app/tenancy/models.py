"""Control-plane models. Separate metadata from the tenant schema (`app.core.database.Base`).

No tenant staff PII here: only tenant identity, status and hostnames.
"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TENANT_STATUSES = ("active", "suspended")


class ControlBase(DeclarativeBase):
    pass


class Tenant(ControlBase):
    __tablename__ = "tenants"
    __table_args__ = (
        # A check constraint, not a Postgres enum: adding a status later is a plain
        # expand migration, and there is no enum type to drop on downgrade.
        CheckConstraint("status IN ('active', 'suspended')", name="ck_tenants_status"),
    )

    # In P0-2a this equals `instance_id` on the tenant data tables (shared DB).
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    slug: Mapped[str] = mapped_column(String(63), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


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
