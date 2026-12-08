"""Tenant database provisioning and migration (ADR 0001 §4, §7, §10).

Synchronous on purpose: it runs DDL that can't be in a transaction and drives Alembic, which
is synchronous too. Creating databases and roles needs an admin connection for the tenant's
cluster (`admin_url_for`): `TENANT_ADMIN_DATABASE_URL` for the default cluster, and
`TENANT_ADMIN_DATABASE_URLS` (JSON, host -> URL) for others. The app itself never uses them.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import uuid
from collections.abc import Iterable
from pathlib import Path

import psycopg2
import psycopg2.errors
from psycopg2 import sql
from sqlalchemy.engine import URL, make_url

from app.core.config import KNOWN_DEV_SECRETS, Settings, get_settings
from app.tenancy.credentials import (
    TenantCredentials,
    TenantDatabase,
    TenantDbSettings,
    tenant_db_url,
)
from app.tenancy.models import PG_IDENTIFIER_PATTERN

BACKEND_DIR = Path(__file__).resolve().parents[2]
_IDENT_RE = re.compile(PG_IDENTIFIER_PATTERN)
MIN_CONTROL_APP_PASSWORD = 16
logger = logging.getLogger(__name__)

# P0-4 squashed the pre-production tenant history into one baseline revision. A database at
# the retired head has exactly the baseline's schema, so `migrate` restamps it; one at any
# older retired revision still has `instance_id` columns and must be recreated.
TENANT_BASELINE = "0001_tenant_baseline"
RETIRED_TENANT_HEAD = "d2b0_drop_instance_id"
RETIRED_TENANT_REVISIONS: dict[str, str | None] = {
    RETIRED_TENANT_HEAD: TENANT_BASELINE,
    **dict.fromkeys(
        (
            "22bb582a1236",
            "bfd74bef5ece",
            "a7d9fb662672",
            "f3810eaf7fb0",
            "3a36cbfe8402",
            "0e5b65a96eeb",
            "8a7d48d38e0e",
            "0a2d788a1cf7",
            "6c72744fd9e9",
            "ccf1f1b872e5",
        )
    ),
}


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


# --------------------------------------------------------------------------- configuration


def admin_database_url(settings: Settings | None = None) -> str:
    """Admin URL of the default tenant cluster."""
    url = (get_settings() if settings is None else settings).tenant_admin_database_url
    if not url:
        raise ProvisioningError("TENANT_ADMIN_DATABASE_URL must be set to provision tenants")
    return url


def admin_url_for(db_host: str | None, settings: Settings | None = None) -> str:
    """Admin URL for the cluster a tenant lives on. Fails clearly if none is configured."""
    settings = get_settings() if settings is None else settings
    default = settings.tenant_admin_database_url
    if db_host is None:
        if not default:
            raise ProvisioningError("TENANT_ADMIN_DATABASE_URL must be set to provision tenants")
        return default
    try:
        by_host = json.loads(settings.tenant_admin_database_urls or "{}")
    except json.JSONDecodeError as exc:
        raise ProvisioningError("TENANT_ADMIN_DATABASE_URLS must be a JSON object") from exc
    if not isinstance(by_host, dict):
        raise ProvisioningError("TENANT_ADMIN_DATABASE_URLS must be a JSON object")
    if db_host in by_host:
        return by_host[db_host]
    if default and make_url(default).host == db_host:
        return default
    raise ProvisioningError(
        f"no admin URL for cluster {db_host!r}: add it to TENANT_ADMIN_DATABASE_URLS"
    )


def control_admin_url(settings: Settings | None = None) -> str:
    """Admin (writing) URL of the control plane, for the CLI and control-plane migrations.
    The app's runtime CONTROL_DATABASE_URL uses the read-only `control_app` role."""
    settings = get_settings() if settings is None else settings
    url = settings.control_admin_database_url or settings.control_database_url
    if not url:
        raise ProvisioningError("CONTROL_ADMIN_DATABASE_URL must be set")
    return url


def control_app_credentials(*, require_password: bool = True) -> tuple[str, str]:
    """(role, password) of the app's read-only control-plane role, from the settings."""
    settings = get_settings()
    role = check_identifier(settings.control_app_db_role)
    password = settings.control_app_db_password
    if require_password and len(password) < MIN_CONTROL_APP_PASSWORD:
        raise ProvisioningError(
            f"CONTROL_APP_DB_PASSWORD must be set (at least {MIN_CONTROL_APP_PASSWORD} chars)"
        )
    if require_password and settings.is_production and password in KNOWN_DEV_SECRETS:
        raise ProvisioningError("CONTROL_APP_DB_PASSWORD is a development default")
    return role, password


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


# --------------------------------------------------------------------------- provisioning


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
    is the only non-superuser with CONNECT on it (besides a non-superuser admin, which
    becomes a member of the role). Migrations run as the tenant role.

    It also revokes CONNECT/TEMPORARY from PUBLIC on the cluster's non-tenant databases
    (`postgres`, the admin URL's database and `non_tenant_databases`, e.g. the control
    plane), so a tenant role can connect to its own database only (ADR 0001 §4), and then
    verifies with `has_database_privilege` that this took effect (a non-superuser admin on a
    managed cluster may lack the right to revoke, which Postgres only warns about).
    """
    check_identifier(db.db_name)
    check_identifier(db.db_role)
    admin = make_url(admin_url)
    if db.db_host and db.db_host != admin.host:
        raise ProvisioningError("tenant db_host differs from the admin URL's host")
    role, name = sql.Identifier(db.db_role), sql.Identifier(db.db_name)
    verifier = scram_sha256_verifier(credentials.password_for(db.tenant_id))
    restricted = {"postgres", admin.database, *non_tenant_databases} - {None, db.db_name}

    conn = _connect(admin_url)
    conn.autocommit = True  # CREATE DATABASE can't run in a transaction
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication "
                "OR rolbypassrls FROM pg_roles WHERE rolname = %s",
                (db.db_role,),
            )
            existing_role = cur.fetchone()
            if existing_role is None:
                cur.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
                        "NOBYPASSRLS PASSWORD %s"
                    ).format(role),
                    (verifier,),
                )
            elif existing_role[0]:
                raise ProvisioningError(f"role {db.db_role} exists with privileged attributes")
            else:
                # Only LOGIN + password: a non-superuser admin may not even mention SUPERUSER.
                cur.execute(sql.SQL("ALTER ROLE {} LOGIN PASSWORD %s").format(role), (verifier,))
            # Managed clusters (no superuser): a CREATEROLE admin only gets ADMIN OPTION on the
            # roles it creates (PG16+), but `CREATE DATABASE ... OWNER`, `ALTER SCHEMA ...
            # OWNER` and `drop` need it to be a member of the tenant role. Superusers needn't.
            cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            if not cur.fetchone()[0]:
                cur.execute(sql.SQL("GRANT {} TO CURRENT_USER").format(role))
            cur.execute(
                "SELECT datname FROM pg_database WHERE datname = ANY(%s)", (sorted(restricted),)
            )
            existing = [row[0] for row in cur.fetchall()]
            for other in existing:
                cur.execute(
                    "SELECT has_database_privilege('public', %s, 'CONNECT') "
                    "OR has_database_privilege('public', %s, 'TEMPORARY')",
                    (other, other),
                )
                if not cur.fetchone()[0]:
                    continue  # already locked down (e.g. by the cluster owner)
                try:
                    cur.execute(
                        sql.SQL("REVOKE CONNECT, TEMPORARY ON DATABASE {} FROM PUBLIC").format(
                            sql.Identifier(other)
                        )
                    )
                except psycopg2.errors.InsufficientPrivilege:
                    # A non-owner admin on a managed cluster. Postgres refuses (or only warns,
                    # if the admin holds some privilege): verify_connect_isolation reports it.
                    pass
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
            verify_connect_isolation(cur, db, existing)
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


def verify_connect_isolation(cur, db: TenantDatabase, non_tenant_databases: list[str]) -> None:
    """Raise unless PUBLIC can't connect to the tenant DB and the tenant role can't connect
    to any of `non_tenant_databases`."""
    problems = []
    cur.execute("SELECT has_database_privilege('public', %s, 'CONNECT')", (db.db_name,))
    if cur.fetchone()[0]:
        problems.append(f"PUBLIC can still connect to {db.db_name}")
    for other in non_tenant_databases:
        cur.execute("SELECT has_database_privilege(%s, %s, 'CONNECT')", (db.db_role, other))
        if cur.fetchone()[0]:
            problems.append(f"{db.db_role} can still connect to {other}")
    if problems:
        raise ProvisioningError(
            "REVOKE CONNECT did not take effect: "
            + "; ".join(problems)
            + ". On a managed cluster the admin may not own these databases: have their "
            "owner run `REVOKE CONNECT, TEMPORARY ON DATABASE <db> FROM PUBLIC`, then rerun."
        )


# --------------------------------------------------------------------------- migrations


def _alembic_config(url: URL):
    from alembic.config import Config

    cfg = Config()  # no ini file: don't let Alembic reconfigure the caller's logging
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["tenant_url"] = url.set(drivername="postgresql+psycopg2")
    return cfg


def tenant_revision(url: URL) -> str | None:
    """The tenant database's current Alembic revision (None if unversioned)."""
    conn = _connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.alembic_version') IS NOT NULL")
            if not cur.fetchone()[0]:
                return None
            cur.execute("SELECT version_num FROM alembic_version")
            row = cur.fetchone()
    finally:
        conn.close()
    return row[0] if row else None


def _effective_revision(current: str | None) -> str | None:
    """`current`, or the revision that replaced it if it was retired by the P0-4 squash."""
    if current not in RETIRED_TENANT_REVISIONS:
        return current
    replacement = RETIRED_TENANT_REVISIONS[current]
    if replacement is None:
        raise ProvisioningError(
            f"tenant database is at retired revision {current!r}, from before "
            f"{RETIRED_TENANT_HEAD!r} (the schema the {TENANT_BASELINE!r} baseline replaced): "
            "it can't be migrated. Recreate the database (no production data existed then)."
        )
    return replacement


def _restamp_retired_revision(url: URL, current: str) -> str:
    """Restamp a database at the retired head to the baseline that replaced it.

    Safe because the retired head's schema is identical to the baseline's (same tables,
    columns, constraints and enum types; checked with pg_dump when the history was
    squashed) and Alembic only records a revision once its migration has committed.
    """
    replacement = _effective_revision(current)
    conn = _connect(url)
    try:
        with conn, conn.cursor() as cur:  # one transaction
            cur.execute(
                "UPDATE alembic_version SET version_num = %s WHERE version_num = %s",
                (replacement, current),
            )
            if cur.rowcount != 1:
                raise ProvisioningError(f"alembic_version changed while restamping {current!r}")
    finally:
        conn.close()
    logger.info(
        "tenant database %s: restamped retired revision %s -> %s",
        url.database,
        current,
        replacement,
    )
    return replacement


def _is_downgrade(cfg, current: str | None, target: str) -> bool:
    if target == "base" or target.startswith("-"):
        return True
    if target in ("head", "heads") or target.startswith("+") or current is None:
        return False
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(cfg)
    ancestors = {rev.revision for rev in script.iterate_revisions(current, "base")}
    return target in ancestors and target != current


def _reaches_base(cfg, current: str | None, target: str) -> bool:
    """Would `target` take a database at `current` all the way down to base (every table
    dropped)? True for `base`, and for `-N` once N covers every revision below `current`."""
    if target == "base":
        return True
    if not target.startswith("-") or current is None:
        return False
    try:
        steps = int(target[1:])
    except ValueError:
        return False
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(cfg)
    return steps >= len(list(script.iterate_revisions(current, "base")))


def is_tenant_downgrade(url: URL, revision: str) -> bool:
    """Would moving this tenant database to `revision` be a downgrade?"""
    current = _effective_revision(tenant_revision(url))
    return _is_downgrade(_alembic_config(url), current, revision)


def tenant_target_is_base(url: URL, revision: str) -> bool:
    """Would moving this tenant database to `revision` drop its whole schema?"""
    current = _effective_revision(tenant_revision(url))
    return _reaches_base(_alembic_config(url), current, revision)


def migrate_tenant_database(url: URL, revision: str = "head", *, allow_downgrade=False) -> None:
    """Move one tenant database (as its own role) to `revision`: upgrades for head / newer
    revisions, downgrades for `base`, `-N` or an ancestor of the current revision. Downgrades
    destroy data (dropped tables and columns), so they need `allow_downgrade=True`.

    A database at the retired head (`RETIRED_TENANT_HEAD`) is first restamped to the
    baseline that replaced it; one at an older retired revision is refused."""
    from alembic import command

    cfg = _alembic_config(url)
    current = tenant_revision(url)
    if current in RETIRED_TENANT_REVISIONS:
        current = _restamp_retired_revision(url, current)
    if _is_downgrade(cfg, current, revision):
        if not allow_downgrade:
            raise ProvisioningError(
                f"revision {revision!r} is a downgrade, which can destroy data: refused"
            )
        command.downgrade(cfg, revision)
    else:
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
