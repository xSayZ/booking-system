"""Minimal tenant database provisioning (ADR 0001 §4, §10). Used by tests and dev now;
P0-2c wraps it in the full lifecycle CLI (create with first admin, migrate --all, export, drop).

Synchronous on purpose: it runs DDL that can't be in a transaction and drives Alembic, which
is synchronous too. It needs an admin (superuser or CREATEDB + CREATEROLE) connection,
`TENANT_ADMIN_DATABASE_URL`; the app itself never uses it at runtime.
"""

import base64
import hashlib
import hmac
import os
import re
import uuid
from collections.abc import Iterable
from pathlib import Path

import psycopg2
from psycopg2 import sql
from sqlalchemy.engine import URL, make_url

from app.tenancy.credentials import (
    TenantCredentials,
    TenantDatabase,
    TenantDbSettings,
    tenant_db_url,
)
from app.tenancy.models import PG_IDENTIFIER_PATTERN

BACKEND_DIR = Path(__file__).resolve().parents[2]
_IDENT_RE = re.compile(PG_IDENTIFIER_PATTERN)


class ProvisioningError(Exception):
    pass


def default_db_identifier(slug: str) -> str:
    """`tenant_<slug>` with anything but [a-z0-9_] replaced by `_` (same as migration c0a2)."""
    name = ("tenant_" + re.sub(r"[^a-z0-9_]", "_", slug.lower()))[:63]
    check_identifier(name)
    return name


def check_identifier(name: str) -> str:
    if not _IDENT_RE.fullmatch(name):
        raise ProvisioningError(f"not a plain Postgres identifier: {name!r}")
    return name


def _connect(url: str | URL, database: str | None = None):
    u = make_url(url) if isinstance(url, str) else url
    return psycopg2.connect(
        host=u.host,
        port=u.port or 5432,
        user=u.username,
        password=u.password,
        dbname=database or u.database,
    )


def admin_database_url() -> str:
    url = os.environ.get("TENANT_ADMIN_DATABASE_URL")
    if not url:
        raise ProvisioningError("TENANT_ADMIN_DATABASE_URL must be set to provision tenants")
    return url


def scram_sha256_verifier(
    password: str, *, salt: bytes | None = None, iterations: int = 4096
) -> str:
    """Postgres SCRAM-SHA-256 verifier (RFC 5802/7677), computed client-side.

    Sent as the role's PASSWORD, so the plaintext never appears in SQL text (and hence never
    in server logs: `log_statement`, `log_min_error_statement`, pgaudit). Postgres stores a
    value of this form as-is. Our passwords are ASCII hex, so SASLprep is the identity.
    """
    salt = os.urandom(16) if salt is None else salt
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def provision_tenant_database(
    db: TenantDatabase,
    *,
    admin_url: str,
    settings: TenantDbSettings,
    credentials: TenantCredentials,
    revision: str = "head",
    non_tenant_databases: Iterable[str] = (),
) -> None:
    """Create (or update) the tenant's role and database, then migrate it to `revision`.

    Idempotent: re-running re-sets the role's password (use after rotating the master
    secret) and migrates. The role can log in, owns its database and `public` schema, and
    is the only non-superuser with CONNECT on it. Migrations run as the tenant role.

    It also revokes CONNECT/TEMPORARY from PUBLIC on the cluster's non-tenant databases
    (`postgres`, the admin URL's database and `non_tenant_databases`, e.g. the control
    plane), so a tenant role can connect to its own database only (ADR 0001 §4).
    """
    check_identifier(db.db_name)
    check_identifier(db.db_role)
    admin = make_url(admin_url)
    if db.db_host and db.db_host != admin.host:
        raise ProvisioningError("tenant db_host differs from TENANT_ADMIN_DATABASE_URL's host")
    role, name = sql.Identifier(db.db_role), sql.Identifier(db.db_name)
    verifier = scram_sha256_verifier(credentials.password_for(db.tenant_id))
    restricted = {"postgres", admin.database, *non_tenant_databases} - {None, db.db_name}

    conn = _connect(admin_url)
    conn.autocommit = True  # CREATE DATABASE can't run in a transaction
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (db.db_role,))
            verb = "ALTER" if cur.fetchone() else "CREATE"
            cur.execute(
                sql.SQL(
                    "{} ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
                    "NOBYPASSRLS PASSWORD %s"
                ).format(sql.SQL(verb), role),
                (verifier,),
            )
            cur.execute(
                "SELECT datname FROM pg_database WHERE datname = ANY(%s)", (sorted(restricted),)
            )
            for (other,) in cur.fetchall():
                cur.execute(
                    sql.SQL("REVOKE CONNECT, TEMPORARY ON DATABASE {} FROM PUBLIC").format(
                        sql.Identifier(other)
                    )
                )
            cur.execute(
                "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s",
                (db.db_name,),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    sql.SQL(
                        "CREATE DATABASE {} OWNER {} TEMPLATE template0 ENCODING 'UTF8'"
                    ).format(name, role)
                )
            elif row[0] != db.db_role:
                raise ProvisioningError(f"database {db.db_name} exists with another owner")
            # Only the tenant's own role (and superusers) may connect (ADR 0001 §4).
            cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(name))
            cur.execute(sql.SQL("GRANT CONNECT, TEMPORARY ON DATABASE {} TO {}").format(name, role))
    finally:
        conn.close()

    conn = _connect(admin_url, database=db.db_name)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("ALTER SCHEMA public OWNER TO {}").format(role))
            cur.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
    finally:
        conn.close()

    migrate_tenant_database(tenant_db_url(db, settings, credentials), revision)


def migrate_tenant_database(url: URL, revision: str = "head") -> None:
    """Run the tenant Alembic history against one tenant database (as its own role)."""
    from alembic.config import Config

    from alembic import command

    cfg = Config()  # no ini file: don't let Alembic reconfigure the caller's logging
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["tenant_url"] = url.set(drivername="postgresql+psycopg2")
    command.upgrade(cfg, revision)


def lookup_tenant_database(control_url: str, slug: str) -> TenantDatabase:
    """Synchronous control-plane lookup by slug (for Alembic's `-x tenant=<slug>`)."""
    conn = _connect(make_url(control_url))
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, db_name, db_role, db_host FROM tenants WHERE slug = %s", (slug,)
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if row is None:
        raise ProvisioningError(f"no tenant with slug {slug!r} in the control plane")
    tenant_id, db_name, db_role, db_host = row
    return TenantDatabase(
        tenant_id=uuid.UUID(str(tenant_id)), db_name=db_name, db_role=db_role, db_host=db_host
    )
