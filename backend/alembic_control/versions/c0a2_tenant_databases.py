"""control plane: tenant database name, role and optional host (P0-2b)

Revision ID: c0a2_tenant_databases
Revises: c0a1_control_initial
Create Date: 2026-12-06

Existing tenants get `tenant_<slug>` (non [a-z0-9_] characters become `_`) as both database
and role name. No password column: credentials come from `TenantCredentials` (ADR 0001 §4).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c0a2_tenant_databases"
down_revision: str | None = "c0a1_control_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IDENT = "^[a-z_][a-z0-9_]{0,62}$"


def upgrade() -> None:
    op.add_column("tenants", sa.Column("db_name", sa.String(length=63), nullable=True))
    op.add_column("tenants", sa.Column("db_role", sa.String(length=63), nullable=True))
    op.add_column("tenants", sa.Column("db_host", sa.String(length=253), nullable=True))
    op.execute(
        "UPDATE tenants SET "
        "db_name = left('tenant_' || regexp_replace(lower(slug), '[^a-z0-9_]', '_', 'g'), 63), "
        "db_role = left('tenant_' || regexp_replace(lower(slug), '[^a-z0-9_]', '_', 'g'), 63)"
    )
    op.alter_column("tenants", "db_name", nullable=False)
    op.alter_column("tenants", "db_role", nullable=False)
    op.create_unique_constraint("tenants_db_name_key", "tenants", ["db_name"])
    op.create_unique_constraint("tenants_db_role_key", "tenants", ["db_role"])
    op.create_check_constraint("ck_tenants_db_name", "tenants", f"db_name ~ '{_IDENT}'")
    op.create_check_constraint("ck_tenants_db_role", "tenants", f"db_role ~ '{_IDENT}'")


def downgrade() -> None:
    op.drop_constraint("ck_tenants_db_role", "tenants", type_="check")
    op.drop_constraint("ck_tenants_db_name", "tenants", type_="check")
    op.drop_constraint("tenants_db_role_key", "tenants", type_="unique")
    op.drop_constraint("tenants_db_name_key", "tenants", type_="unique")
    op.drop_column("tenants", "db_host")
    op.drop_column("tenants", "db_role")
    op.drop_column("tenants", "db_name")
