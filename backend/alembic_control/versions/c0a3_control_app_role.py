"""control plane: read-only runtime role for the app; `provisioning` tenant status (P0-2c)

Revision ID: c0a3_control_app_role
Revises: c0a2_tenant_databases
Create Date: 2026-12-06

The app resolves tenants with a non-superuser role (default `control_app`, or
CONTROL_APP_DB_ROLE) that can CONNECT to this database and SELECT `tenants` and
`tenant_hostnames`, nothing else. Writes go through the CLI, which runs as the admin.
Its password comes from CONTROL_APP_DB_PASSWORD and is sent as a SCRAM verifier (never in
plaintext). CONNECT/TEMPORARY on this database are revoked from PUBLIC: any other
non-superuser role (metrics, backup agents) needs an explicit GRANT CONNECT.
An existing role is adopted (only LOGIN + password reset) unless it is privileged or a
tenant role, which is refused. The downgrade drops the role only if this migration created
it (marked by a role comment), and keeps PUBLIC's CONNECT revoked (see `downgrade`).

New control-plane tables are NOT readable by the role unless a migration grants it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.tenancy.provisioning import control_app_credentials, scram_sha256_verifier

revision: str = "c0a3_control_app_role"
down_revision: str | None = "c0a2_tenant_databases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Marks the role as created by this migration (in pg_shdescription): only such a role is
# dropped on downgrade. A role that existed before is adopted, never dropped.
OWNED_MARKER = "booking control plane: read-only app role, created by migration c0a3"


def _q(conn, ident: str) -> str:
    return conn.dialect.identifier_preparer.quote(ident)


def _role_info(conn, role_name: str):
    """(privileged, is_tenant_role, owned_by_this_migration) or None if the role is absent."""
    row = conn.execute(
        sa.text(
            "SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls "
            "  OR rolname = current_user, "
            "left(rolname, 7) = 'tenant_' OR EXISTS (SELECT 1 FROM tenants WHERE db_role = rolname), "
            "shobj_description(oid, 'pg_authid') IS NOT DISTINCT FROM :marker "
            "FROM pg_roles WHERE rolname = :r"
        ),
        {"r": role_name, "marker": OWNED_MARKER},
    ).one_or_none()
    return tuple(row) if row is not None else None


def upgrade() -> None:
    op.drop_constraint("ck_tenants_status", "tenants", type_="check")
    op.create_check_constraint(
        "ck_tenants_status", "tenants", "status IN ('provisioning', 'active', 'suspended')"
    )

    conn = op.get_bind()
    role_name, password = control_app_credentials()
    role = _q(conn, role_name)
    database = _q(conn, conn.execute(sa.text("SELECT current_database()")).scalar())
    # psycopg2 interpolates client-side, so parameters work in these utility statements.
    # The password is sent as a SCRAM verifier, never itself.
    verifier = scram_sha256_verifier(password)
    info = _role_info(conn, role_name)
    if info is None:
        conn.exec_driver_sql(
            f"CREATE ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
            "NOBYPASSRLS PASSWORD %s",
            (verifier,),
        )
        conn.exec_driver_sql(f"COMMENT ON ROLE {role} IS %s", (OWNED_MARKER,))
    else:
        privileged, tenant_role, _owned = info
        if privileged or tenant_role:
            # A misconfigured CONTROL_APP_DB_ROLE (the admin, a tenant's role): resetting its
            # password and granting it the control plane would break that role's user.
            raise RuntimeError(
                f"CONTROL_APP_DB_ROLE={role_name!r} is an existing "
                f"{'privileged' if privileged else 'tenant'} role: refusing to use it as the "
                "app's read-only control-plane role"
            )
        # Only LOGIN + password: a non-superuser admin may not even mention SUPERUSER.
        conn.exec_driver_sql(f"ALTER ROLE {role} LOGIN PASSWORD %s", (verifier,))
    op.execute(f"REVOKE CONNECT, TEMPORARY ON DATABASE {database} FROM PUBLIC")
    op.execute(f"GRANT CONNECT ON DATABASE {database} TO {role}")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {role}")
    op.execute(f"GRANT SELECT ON tenants, tenant_hostnames TO {role}")


def downgrade() -> None:
    conn = op.get_bind()
    role_name, _ = control_app_credentials(require_password=False)
    role = _q(conn, role_name)
    database = _q(conn, conn.execute(sa.text("SELECT current_database()")).scalar())
    info = _role_info(conn, role_name)
    # Leave a privileged or tenant role alone entirely (CONTROL_APP_DB_ROLE misconfigured).
    if info is not None and not (info[0] or info[1]):
        op.execute(f"REVOKE ALL ON tenants, tenant_hostnames FROM {role}")
        op.execute(f"REVOKE ALL ON SCHEMA public FROM {role}")
        op.execute(f"REVOKE ALL ON DATABASE {database} FROM {role}")
        if info[2]:  # created by upgrade(): drop it; an adopted role stays
            op.execute(f"DROP ROLE {role}")
    # CONNECT/TEMPORARY stay revoked from PUBLIC on purpose: tenant provisioning (P0-2b)
    # revokes them too, so re-granting here would let every tenant role reach the control
    # plane. The pre-c0a3 app connects as the admin, which doesn't need PUBLIC's grant.

    op.execute("UPDATE tenants SET status = 'suspended' WHERE status = 'provisioning'")
    op.drop_constraint("ck_tenants_status", "tenants", type_="check")
    op.create_check_constraint("ck_tenants_status", "tenants", "status IN ('active', 'suspended')")
