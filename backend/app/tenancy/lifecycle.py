"""Tenant lifecycle (ADR 0001 §7, §10): create, migrate, suspend/activate, export, drop.

Used by `python -m app.tenancy` (see `__main__`). Synchronous: these are operator commands.
Control-plane writes use the control-plane admin URL; tenant data is read and written as the
tenant's own role. Output (`ctx.out`) contains IDs, slugs and identifiers only, never
personal data or secrets.
"""

import hashlib
import json
import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import BinaryIO

from psycopg2 import sql
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.tenancy.credentials import (
    HmacTenantCredentials,
    TenantCredentials,
    TenantDatabase,
    TenantDbSettings,
    load_tenant_db_settings,
    tenant_db_url,
)
from app.tenancy.models import Tenant, TenantHostname
from app.tenancy.provisioning import (
    RETIRED_TENANT_REVISIONS,
    ProvisioningError,
    _connect,
    admin_url_for,
    check_identifier,
    control_admin_url,
    default_db_identifier,
    is_tenant_downgrade,
    migrate_tenant_database,
    provision_tenant_database,
    tenant_revision,
    tenant_target_is_base,
)
from app.tenancy.resolver import CACHE_TTL_SECONDS, normalize_host

EXPORT_FORMAT = "booking-tenant-export"
EXPORT_FORMAT_VERSION = 1


class LifecycleError(Exception):
    pass


_DIAG_IDENTIFIERS = ("schema_name", "table_name", "column_name", "constraint_name", "datatype_name")


def describe_error(exc: BaseException) -> str:
    """Class name, SQLSTATE and the object names Postgres reports, e.g.
    `NotNullViolation sqlstate=23502 table=users column=id`. Never any message text: both
    DETAIL ("Failing row contains ...") and the primary message (`invalid input syntax for
    type integer: "<value>"`) can contain row values, i.e. personal data."""
    orig = getattr(exc, "orig", None) or exc  # SQLAlchemy wraps the driver's error
    parts = [type(orig).__name__]
    diag = getattr(orig, "diag", None)
    if diag is not None:
        if diag.sqlstate:
            parts.append(f"sqlstate={diag.sqlstate}")
        for attr in _DIAG_IDENTIFIERS:
            value = getattr(diag, attr, None)
            if value:
                parts.append(f"{attr.removesuffix('_name')}={value}")
    return " ".join(parts)


@dataclass
class LifecycleContext:
    control_admin_url: str
    settings: TenantDbSettings
    credentials: TenantCredentials
    admin_url_for: Callable[[str | None], str]
    # Databases on the cluster that tenant roles must not connect to (the control plane).
    non_tenant_databases: tuple[str, ...]
    out: Callable[[str], None] = print
    # APP_ENV: destructive dev-only commands (seed-demo, migrating to base) check it.
    app_env: str = field(default_factory=lambda: get_settings().app_env)

    @classmethod
    def from_env(cls) -> "LifecycleContext":
        settings = load_tenant_db_settings()
        control_url = control_admin_url()
        return cls(
            control_admin_url=control_url,
            settings=settings,
            credentials=HmacTenantCredentials(settings.master_secret),
            admin_url_for=admin_url_for,
            non_tenant_databases=(make_url(control_url).database,),
        )

    def tenant_url(self, db: TenantDatabase):
        return tenant_db_url(db, self.settings, self.credentials, drivername="postgresql+psycopg2")


def _sync(url: str) -> str:
    return url.replace("postgresql+asyncpg", "postgresql+psycopg2")


@contextmanager
def _control(ctx: LifecycleContext) -> Iterator[Session]:
    engine = create_engine(_sync(ctx.control_admin_url), poolclass=NullPool)
    try:
        with Session(engine, expire_on_commit=False) as session, session.begin():
            yield session
    finally:
        engine.dispose()


@contextmanager
def _tenant(ctx: LifecycleContext, db: TenantDatabase) -> Iterator[Session]:
    engine = create_engine(ctx.tenant_url(db), poolclass=NullPool)
    try:
        with Session(engine, expire_on_commit=False) as session, session.begin():
            yield session
    finally:
        engine.dispose()


def _database(tenant: Tenant) -> TenantDatabase:
    return TenantDatabase(
        tenant_id=tenant.id, db_name=tenant.db_name, db_role=tenant.db_role, db_host=tenant.db_host
    )


def _by_slug(session: Session, slug: str) -> Tenant | None:
    return session.execute(select(Tenant).where(Tenant.slug == slug)).scalar_one_or_none()


def _require(session: Session, slug: str) -> Tenant:
    tenant = _by_slug(session, slug)
    if tenant is None:
        raise LifecycleError(f"no tenant with slug {slug!r}")
    return tenant


def _normalize_hosts(hostnames: list[str]) -> list[str]:
    normalized = []
    for raw in hostnames:
        host = normalize_host(raw)
        if host is None or host != raw.strip().lower().rstrip("."):
            raise LifecycleError(f"invalid hostname (no port, no IP literal): {raw!r}")
        normalized.append(host)
    return normalized


def _check_db_host(db_host: str | None) -> str | None:
    """A cluster hostname (or None for the default cluster). Plain host, no port/URL."""
    if db_host is None:
        return None
    host = db_host.strip().lower()
    if not host or len(host) > 253 or not all(c.isalnum() or c in ".-" for c in host):
        raise LifecycleError(f"invalid --db-host (a plain hostname or IP): {db_host!r}")
    return host


def _map_hostnames(ctx: LifecycleContext, session: Session, tenant_id, hosts: list[str]) -> None:
    for host in hosts:
        existing = session.get(TenantHostname, host)
        if existing is None:
            session.add(TenantHostname(hostname=host, tenant_id=tenant_id))
            ctx.out(f"mapped {host} -> {tenant_id}")
        elif existing.tenant_id != tenant_id:
            raise LifecycleError(f"hostname {host} already belongs to {existing.tenant_id}")


# --------------------------------------------------------------------------- register


def register(
    ctx: LifecycleContext,
    slug: str,
    hostnames: list[str],
    tenant_id: uuid.UUID,
    name: str,
    db_name: str | None = None,
    db_role: str | None = None,
    db_host: str | None = None,
) -> None:
    """Map a tenant + hostnames in the control plane (no database work). Idempotent."""
    hosts = _normalize_hosts(hostnames)
    db_host = _check_db_host(db_host)
    db_name = check_identifier(db_name) if db_name else default_db_identifier(slug)
    db_role = check_identifier(db_role) if db_role else default_db_identifier(slug)
    with _control(ctx) as session:
        tenant = session.get(Tenant, tenant_id)
        by_slug = _by_slug(session, slug)
        if by_slug is not None and by_slug.id != tenant_id:
            raise LifecycleError(f"slug {slug!r} already belongs to tenant {by_slug.id}")
        if tenant is None:
            session.add(
                Tenant(
                    id=tenant_id,
                    slug=slug,
                    name=name,
                    db_name=db_name,
                    db_role=db_role,
                    db_host=db_host,
                )
            )
            ctx.out(
                f"created tenant {tenant_id} ({slug}, db {db_name}, role {db_role}, "
                f"cluster {db_host or 'default'})"
            )
        elif tenant.slug != slug:
            raise LifecycleError(f"tenant {tenant_id} already has slug {tenant.slug!r}")
        else:
            ctx.out(f"tenant {tenant_id} ({slug}) already registered (db {tenant.db_name})")
        session.flush()
        _map_hostnames(ctx, session, tenant_id, hosts)


def provision(ctx: LifecycleContext, slug: str, revision: str = "head") -> None:
    with _control(ctx) as session:
        db = _database(_require(session, slug))
    provision_tenant_database(
        db,
        admin_url=ctx.admin_url_for(db.db_host),
        settings=ctx.settings,
        credentials=ctx.credentials,
        revision=revision,
        non_tenant_databases=ctx.non_tenant_databases,
    )
    ctx.out(f"provisioned {db.db_name} (role {db.db_role}) for tenant {db.tenant_id} at {revision}")


# --------------------------------------------------------------------------- create


@dataclass(frozen=True)
class CreateResult:
    tenant_id: uuid.UUID
    admin_user_id: uuid.UUID | None  # None if the tenant already existed (nothing done)


def create(
    ctx: LifecycleContext,
    slug: str,
    name: str,
    hostnames: list[str],
    admin_email: str,
    admin_name: str | None = None,
    tenant_id: uuid.UUID | None = None,
    db_host: str | None = None,
) -> CreateResult:
    """Register, provision + migrate, write the settings row and the first admin, activate.

    Resumable: the tenant is registered as `provisioning` (never served) and only becomes
    `active` at the very end, so rerunning after any failure finishes the job; each step is
    idempotent. A tenant that is already `active` or `suspended` is left untouched.

    `db_host` places the tenant on another cluster than the default (TENANT_DB_HOST); its
    admin URL must be in TENANT_ADMIN_DATABASE_URLS.
    """
    if not hostnames:
        raise LifecycleError("at least one --host is required")
    hosts = _normalize_hosts(hostnames)
    db_host = _check_db_host(db_host)
    ctx.admin_url_for(db_host)  # fail before writing anything if the cluster is unknown
    try:
        admin_email = TypeAdapter(EmailStr).validate_python(admin_email.strip())
    except ValidationError:
        raise LifecycleError("--admin-email is not a valid email address") from None

    with _control(ctx) as session:
        tenant = _by_slug(session, slug)
        if tenant is not None and tenant.status != "provisioning":
            ctx.out(f"tenant {tenant.id} ({slug}) already exists ({tenant.status}): nothing to do")
            return CreateResult(tenant.id, None)
        if tenant is None:
            db_name = default_db_identifier(slug)
            tenant = Tenant(
                id=tenant_id or uuid.uuid4(),
                slug=slug,
                name=name,
                status="provisioning",
                db_name=db_name,
                db_role=db_name,
                db_host=db_host,
            )
            session.add(tenant)
            session.flush()
            ctx.out(f"registered tenant {tenant.id} ({slug}) as provisioning")
        else:
            if tenant.db_host != db_host:
                raise LifecycleError(
                    f"tenant {slug!r} is being created on cluster "
                    f"{tenant.db_host or 'default'}: rerun with the same --db-host"
                )
            ctx.out(f"resuming creation of tenant {tenant.id} ({slug})")
        _map_hostnames(ctx, session, tenant.id, hosts)
        db = _database(tenant)
        tenant_name = tenant.name

    provision_tenant_database(
        db,
        admin_url=ctx.admin_url_for(db.db_host),
        settings=ctx.settings,
        credentials=ctx.credentials,
        non_tenant_databases=ctx.non_tenant_databases,
    )
    ctx.out(f"provisioned {db.db_name} (role {db.db_role}) at head")

    _ensure_settings_row(ctx, db, tenant_name)
    admin_id = _ensure_first_admin(ctx, db, admin_email, admin_name)

    with _control(ctx) as session:
        tenant = _require(session, slug)
        if tenant.status == "provisioning":
            tenant.status = "active"
    ctx.out(f"tenant {db.tenant_id} ({slug}) is active; first admin user {admin_id}")
    return CreateResult(db.tenant_id, admin_id)


def _ensure_settings_row(ctx: LifecycleContext, db: TenantDatabase, name: str) -> None:
    from app.models import InstanceConfig

    with _tenant(ctx, db) as session:
        if session.get(InstanceConfig, 1) is None:
            session.add(
                InstanceConfig(
                    id=1,
                    name=name,
                    auth_method="magic_link",
                    registration_mode="closed",
                    default_locale="sv",
                    timezone="Europe/Stockholm",
                    first_boot_complete=False,
                )
            )


def _ensure_first_admin(
    ctx: LifecycleContext, db: TenantDatabase, email: str, name: str | None
) -> uuid.UUID:
    from app.models import User

    with _tenant(ctx, db) as session:
        user = session.execute(
            select(User).where(func.lower(User.email) == email.lower())
        ).scalar_one_or_none()
        if user is None:
            user = User(email=email, name=name, auth_method="magic_link", is_admin=True)
            session.add(user)
            session.flush()
        elif not user.is_admin:
            user.is_admin = True
        return user.id


# --------------------------------------------------------------------------- migrate


@dataclass(frozen=True)
class MigrationResult:
    slug: str
    status: str
    before: str | None
    after: str | None
    error: str | None  # exception class name, None if OK

    @property
    def ok(self) -> bool:
        return self.error is None


def migrate(
    ctx: LifecycleContext,
    *,
    slug: str | None = None,
    revision: str = "head",
    allow_downgrade: bool = False,
) -> list[MigrationResult]:
    """Migrate one tenant or all (every status), one by one, continuing past failures.

    Downgrades destroy data (the baseline's downgrade drops bookings, resources, ...). If the
    target is a downgrade for any tenant, nothing is touched unless `allow_downgrade`; `base`
    (or a `-N` that reaches it, e.g. `-1` at the baseline) is refused outside
    APP_ENV=development even then.

    A tenant at the retired pre-P0-4 head is restamped to the baseline first (reported).
    """
    base_refused = f"--revision {revision} drops every table: only with APP_ENV=development"
    if revision == "base" and ctx.app_env != "development":
        raise LifecycleError(base_refused)
    with _control(ctx) as session:
        query = select(Tenant).order_by(Tenant.slug)
        if slug is not None:
            query = query.where(Tenant.slug == slug)
        tenants = [(t.slug, t.status, _database(t)) for t in session.execute(query).scalars()]
    if slug is not None and not tenants:
        raise LifecycleError(f"no tenant with slug {slug!r}")
    if revision.startswith("-") and ctx.app_env != "development":
        reaching_base = []
        for tenant_slug, _status, db in tenants:
            with suppress(Exception):  # unreachable: reported by the loop below
                if tenant_target_is_base(ctx.tenant_url(db), revision):
                    reaching_base.append(tenant_slug)
        if reaching_base:
            raise LifecycleError(f"{base_refused} (reaches base for {', '.join(reaching_base)})")
    if not allow_downgrade:
        downgrading = []
        for tenant_slug, _status, db in tenants:
            # An unreachable tenant is reported (as failed) by the loop below.
            with suppress(Exception):
                if is_tenant_downgrade(ctx.tenant_url(db), revision):
                    downgrading.append(tenant_slug)
        if downgrading:
            raise LifecycleError(
                f"--revision {revision} is a downgrade for {', '.join(downgrading)}, which "
                "can destroy data: nothing was migrated. Pass --allow-downgrade if you mean it."
            )

    results = []
    for tenant_slug, status, db in tenants:
        url = ctx.tenant_url(db)
        before = after = detail = None
        try:
            before = tenant_revision(url)
            if RETIRED_TENANT_REVISIONS.get(before):
                ctx.out(
                    f"{tenant_slug}: restamping retired revision {before} -> "
                    f"{RETIRED_TENANT_REVISIONS[before]} (identical schema, P0-4)"
                )
            migrate_tenant_database(url, revision, allow_downgrade=allow_downgrade)
            after = tenant_revision(url)
            results.append(MigrationResult(tenant_slug, status, before, after, None))
        except Exception as exc:  # report and continue with the next tenant
            results.append(MigrationResult(tenant_slug, status, before, after, type(exc).__name__))
            # Our own messages carry no row values; Postgres' might (describe_error).
            detail = str(exc) if isinstance(exc, ProvisioningError) else describe_error(exc)
        r = results[-1]
        outcome = "OK" if r.ok else f"FAILED ({r.error})"
        ctx.out(f"{r.slug:<24} {r.status:<12} {r.before or '-'} -> {r.after or '-'}  {outcome}")
        if not r.ok:
            if detail != r.error:
                ctx.out(f"    {detail}")
            ctx.out(f"    for a traceback, run Alembic on it alone: alembic -x tenant={r.slug} ...")

    failed = sum(not r.ok for r in results)
    not_active = sorted({r.status for r in results} - {"active"})
    if not_active:
        ctx.out(f"note: {', '.join(not_active)} tenants are migrated too")
    ctx.out(f"{len(results) - failed} ok, {failed} failed (target {revision})")
    return results


# --------------------------------------------------------------------------- status


def set_status(ctx: LifecycleContext, slug: str, status: str) -> None:
    if status not in ("active", "suspended"):
        raise LifecycleError(f"unknown status {status!r}")
    with _control(ctx) as session:
        tenant = _require(session, slug)
        if tenant.status == "provisioning":
            raise LifecycleError(f"tenant {slug!r} is still provisioning: rerun `create`")
        previous, tenant.status = tenant.status, status
    ctx.out(
        f"tenant {tenant.id} ({slug}): {previous} -> {status} "
        f"(running apps notice within {int(CACHE_TTL_SECONDS)} s: resolver cache)"
    )


# --------------------------------------------------------------------------- export


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _open_private(path: Path) -> BinaryIO:
    """A new file only its owner can read: the export holds personal data."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    return os.fdopen(os.open(path, flags, 0o600), "wb")


class _HashingWriter:
    """File-like target for `COPY ... TO STDOUT`: hashes what it gets, optionally keeps it."""

    def __init__(self, target: BinaryIO | None = None) -> None:
        self.digest = hashlib.sha256()
        self._target = target

    def write(self, data: bytes | str) -> int:
        if isinstance(data, str):
            data = data.encode("utf-8")
        self.digest.update(data)
        if self._target is not None:
            self._target.write(data)
        return len(data)


# Session settings that change how values are rendered as text: pinned, so an export and
# `drop`'s later comparison (possibly as another role) produce identical bytes.
_SNAPSHOT_SETTINGS = (
    "SET LOCAL TimeZone = 'UTC'",
    "SET LOCAL DateStyle = 'ISO, YMD'",
    "SET LOCAL IntervalStyle = 'postgres'",
    "SET LOCAL extra_float_digits = 1",
    "SET LOCAL bytea_output = 'hex'",
)


def _order_by(cur, table: str) -> sql.Composable:
    """The table's primary key columns (stable row order), else every column."""
    cur.execute(
        "SELECT a.attname FROM pg_index i "
        "CROSS JOIN LATERAL unnest(i.indkey::int2[]) WITH ORDINALITY AS k(attnum, ord) "
        "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum "
        "WHERE i.indisprimary AND i.indrelid = ("
        "  SELECT c.oid FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        "  WHERE n.nspname = 'public' AND c.relname = %s) "
        "ORDER BY k.ord",
        (table,),
    )
    columns = [row[0] for row in cur.fetchall()]
    if columns:
        return sql.SQL(", ").join(sql.Identifier(c) for c in columns)
    cur.execute(
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = %s",
        (table,),
    )
    return sql.SQL(", ").join(sql.Literal(i) for i in range(1, cur.fetchone()[0] + 1))


def _snapshot(conn, open_file: Callable[[str], BinaryIO] | None) -> tuple[str, dict[str, dict]]:
    """Dump every table of the connected tenant database as CSV (UTF-8, header row), in one
    read-only REPEATABLE READ snapshot. Returns (alembic revision, {table: {rows, sha256}}).
    `open_file(table)` gives the file to write to; without it the data is only hashed."""
    conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
    tables: dict[str, dict] = {}
    try:
        with conn.cursor() as cur:
            for statement in _SNAPSHOT_SETTINGS:
                cur.execute(statement)
            cur.execute("SELECT version_num FROM alembic_version")
            revision = cur.fetchone()[0]
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
                "AND table_name <> 'alembic_version' ORDER BY table_name"
            )
            for name in [row[0] for row in cur.fetchall()]:
                copy = sql.SQL(
                    "COPY (SELECT * FROM {} ORDER BY {}) TO STDOUT "
                    "WITH (FORMAT csv, HEADER true, ENCODING 'UTF8')"
                ).format(sql.Identifier(name), _order_by(cur, name))
                if open_file is None:
                    sink = _HashingWriter()
                    cur.copy_expert(copy.as_string(conn), sink)
                else:
                    with open_file(name) as f:
                        sink = _HashingWriter(f)
                        cur.copy_expert(copy.as_string(conn), sink)
                cur.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(name)))
                tables[name] = {"rows": cur.fetchone()[0], "sha256": sink.digest.hexdigest()}
    finally:
        conn.rollback()
    return revision, tables


def export(ctx: LifecycleContext, slug: str, out_dir: Path) -> Path:
    """Exit-plan export in an open format: one UTF-8 CSV (with header) per table of the
    tenant's database, plus `manifest.json` (tenant, time, schema revision, row counts and
    sha256 per file). Read as the tenant's own role, in one consistent snapshot. Timestamps
    are rendered in UTC. The files are readable by their owner only: they contain personal
    data. Nothing from the rows is printed."""
    with _control(ctx) as session:
        tenant = _require(session, slug)
        db, status = _database(tenant), tenant.status
        tenant_meta = {"id": str(tenant.id), "slug": slug, "name": tenant.name}

    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if any(out_dir.iterdir()):
        raise LifecycleError(f"output directory {out_dir} is not empty")
    out_dir.chmod(0o700)  # also if it existed already (empty)

    exported_at = datetime.now(UTC)
    conn = _connect(ctx.tenant_url(db))
    try:
        revision, tables = _snapshot(conn, lambda name: _open_private(out_dir / f"{name}.csv"))
    finally:
        conn.close()
    for name, entry in tables.items():
        entry["file"] = f"{name}.csv"

    manifest = {
        "format": EXPORT_FORMAT,
        "format_version": EXPORT_FORMAT_VERSION,
        "tenant": tenant_meta,
        "exported_at": exported_at.isoformat(),
        "alembic_revision": revision,
        "tables": tables,
    }
    manifest_path = out_dir / "manifest.json"
    with _open_private(manifest_path) as f:
        f.write(json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"))
    total = sum(t["rows"] for t in tables.values())
    ctx.out(f"exported tenant {db.tenant_id} ({slug}): {len(tables)} tables, {total} rows")
    if status == "active":
        ctx.out("note: the tenant is active, so its data may change after this export")
    ctx.out(f"manifest: {manifest_path}")
    return manifest_path


def verify_export(manifest_path: Path, tenant_id: uuid.UUID) -> dict:
    """Check a manifest belongs to the tenant and every file matches its hash."""
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LifecycleError(f"can't read export manifest {manifest_path}") from exc
    if manifest.get("format") != EXPORT_FORMAT or manifest.get("tenant", {}).get("id") != str(
        tenant_id
    ):
        raise LifecycleError("export manifest is not an export of this tenant")
    for name, entry in manifest.get("tables", {}).items():
        path = manifest_path.parent / entry["file"]
        if not path.is_file() or _sha256(path) != entry["sha256"]:
            raise LifecycleError(f"export file for {name} is missing or doesn't match its hash")
    return manifest


def _check_export_is_current(admin_url: str, db: TenantDatabase, manifest: dict) -> None:
    """Raise unless the tenant database still holds exactly what the export contains."""
    conn = _connect(admin_url, database=db.db_name)
    try:
        revision, tables = _snapshot(conn, None)
    finally:
        conn.close()
    exported = manifest.get("tables", {})
    changed = sorted(
        name
        for name in set(tables) | set(exported)
        if (tables.get(name) or {}).get("sha256") != (exported.get(name) or {}).get("sha256")
    )
    if revision != manifest.get("alembic_revision"):
        changed.insert(0, "alembic_version")
    if changed:
        raise LifecycleError(
            f"the tenant's data changed since the export ({', '.join(changed)}): "
            "export again, then drop"
        )


# --------------------------------------------------------------------------- drop

# How long `pg_terminate_backend` waits for each of the tenant role's sessions to exit.
TERMINATE_TIMEOUT_MS = 5000


def _end_tenant_sessions(cur, db: TenantDatabase) -> None:
    """End the tenant role's sessions on its database and wait until they're gone. Without
    the wait, a backend still in its commit could commit after the comparison's snapshot was
    taken: a booking in neither the export nor (after DROP) the database."""
    cur.execute(
        "SELECT pg_terminate_backend(pid, %s) FROM pg_stat_activity "
        "WHERE datname = %s AND usename = %s",
        (TERMINATE_TIMEOUT_MS, db.db_name, db.db_role),
    )
    cur.execute(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = %s AND usename = %s",
        (db.db_name, db.db_role),
    )
    remaining = cur.fetchone()[0]
    if remaining:
        raise LifecycleError(
            f"{remaining} session(s) of {db.db_role} on {db.db_name} didn't end within "
            f"{TERMINATE_TIMEOUT_MS} ms: nothing dropped, try again"
        )


# `provisioning` too: a creation that was abandoned half-way was never served.
DROPPABLE_STATUSES = ("suspended", "provisioning")


def drop(
    ctx: LifecycleContext,
    slug: str,
    *,
    confirm: str,
    export_manifest: Path | None,
    no_export: bool = False,
) -> None:
    """Drop a suspended tenant's database, role and control-plane rows. Idempotent.

    Safety: `confirm` must repeat the slug; the tenant must be suspended first; and unless
    `no_export`, `export_manifest` must be an intact export of this tenant that still matches
    the database exactly. For that check the database is frozen first (the tenant role loses
    CONNECT and its sessions are ended), so nothing can change between check and DROP. If the
    check fails, CONNECT is given back and nothing is dropped.
    """
    if confirm != slug:
        raise LifecycleError("--confirm must repeat the slug exactly")
    with _control(ctx) as session:
        tenant = _by_slug(session, slug)
        if tenant is None:
            ctx.out(f"no tenant {slug!r} in the control plane: nothing to drop")
            return
        if tenant.status not in DROPPABLE_STATUSES:
            raise LifecycleError(f"tenant {slug!r} is {tenant.status}: suspend it first")
        db = _database(tenant)
    manifest = None
    if export_manifest is not None:
        manifest = verify_export(export_manifest, db.tenant_id)
        ctx.out(f"export files verified: {export_manifest}")
    elif not no_export:
        raise LifecycleError(
            "refusing to drop without an export: pass --export-manifest <path> "
            "(or --no-export-i-understand)"
        )
    else:
        ctx.out("dropping WITHOUT an export (--no-export-i-understand)")

    admin_url = ctx.admin_url_for(db.db_host)
    name, role = sql.Identifier(db.db_name), sql.Identifier(db.db_role)
    conn = _connect(admin_url)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (db.db_role,))
            role_exists = cur.fetchone() is not None
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db.db_name,))
            if cur.fetchone() is None:
                ctx.out(f"database {db.db_name} doesn't exist (dropped earlier)")
            else:
                if role_exists:
                    cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
                    if not cur.fetchone()[0]:
                        # A managed-cluster admin connects through its membership in the
                        # tenant role, which is about to lose CONNECT: grant its own.
                        cur.execute(
                            sql.SQL("GRANT CONNECT ON DATABASE {} TO CURRENT_USER").format(name)
                        )
                    cur.execute(
                        sql.SQL("REVOKE CONNECT, TEMPORARY ON DATABASE {} FROM {}").format(
                            name, role
                        )
                    )
                if manifest is not None:
                    try:
                        if role_exists:
                            _end_tenant_sessions(cur, db)
                        _check_export_is_current(admin_url, db, manifest)
                    except Exception:  # a mismatch or anything else: unfreeze, drop nothing
                        if role_exists:
                            cur.execute(
                                sql.SQL("GRANT CONNECT, TEMPORARY ON DATABASE {} TO {}").format(
                                    name, role
                                )
                            )
                        raise
                    ctx.out("export matches the database")
                cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
                ctx.out(f"dropped database {db.db_name}")
            if role_exists:
                cur.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(role))
                ctx.out(f"dropped role {db.db_role}")
    finally:
        conn.close()

    with _control(ctx) as session:
        tenant = session.get(Tenant, db.tenant_id)
        hosts = (
            session.execute(select(TenantHostname).where(TenantHostname.tenant_id == db.tenant_id))
            .scalars()
            .all()
        )
        for host in hosts:
            session.delete(host)
            ctx.out(f"removed hostname {host.hostname}")
        session.flush()
        if tenant is not None:
            session.delete(tenant)
    ctx.out(f"removed tenant {db.tenant_id} ({slug}) from the control plane")


# --------------------------------------------------------------------------- dev seed


def _next_weekday(today: date) -> date:
    day = today + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def seed_demo(ctx: LifecycleContext, slug: str) -> None:
    """Dev-only demo data. Does nothing if the tenant already has any location."""
    from zoneinfo import ZoneInfo

    from app.core.timezones import slot_utc
    from app.models import BookableWindow, Booking, Location, Resource, Room, User

    if ctx.app_env != "development":
        raise LifecycleError("seed-demo is only allowed with APP_ENV=development")
    with _control(ctx) as session:
        tenant = _require(session, slug)
        if tenant.status == "provisioning":
            raise LifecycleError(f"tenant {slug!r} is still provisioning: rerun `create`")
        db = _database(tenant)

    with _tenant(ctx, db) as session:
        if session.execute(select(func.count()).select_from(Location)).scalar():
            ctx.out(f"tenant {db.tenant_id} ({slug}) already has data: nothing to seed")
            return
        staff = session.execute(
            select(User).where(User.email == "staff@example.org")
        ).scalar_one_or_none()
        if staff is None:
            staff = User(email="staff@example.org", name="Demo Personal", auth_method="magic_link")
            session.add(staff)
        location = Location(
            name="Simuleringscentrum Demo", timezone="Europe/Stockholm", active=True
        )
        session.add(location)
        session.flush()
        room_1 = Room(name="Simuleringssal 1", location_id=location.id, capacity=12)
        room_2 = Room(name="Färdighetsrum A", location_id=location.id, capacity=6)
        ultrasound = Resource(name="Ultraljudsapparat", location_id=location.id, pool_size=2)
        session.add_all([room_1, room_2, ultrasound])
        session.flush()
        slots = [(time(8), time(10)), (time(10), time(12)), (time(13), time(15))]
        for entity, entity_type in ((room_1, "room"), (room_2, "room"), (ultrasound, "resource")):
            for start, end in slots:
                session.add(
                    BookableWindow(
                        entity_id=entity.id,
                        entity_type=entity_type,
                        location_id=location.id,
                        day_of_week=[0, 1, 2, 3, 4],
                        start_time=start,
                        end_time=end,
                    )
                )
        # The 08:00–10:00 slot in the location's timezone, stored as UTC (P0-5).
        day = _next_weekday(datetime.now(UTC).date())
        start, end = slot_utc(day, time(8), time(10), ZoneInfo(location.timezone))
        session.add(
            Booking(
                location_id=location.id,
                entity_id=room_1.id,
                entity_type="room",
                booked_by=staff.id,
                start_time=start,
                end_time=end,
                title="Demo: simuleringsövning",
                status="confirmed",
                admin_status="pending_review",
                created_at=datetime.now(UTC),
            )
        )
    ctx.out(f"seeded demo data into tenant {db.tenant_id} ({slug})")


__all__ = [
    "DROPPABLE_STATUSES",
    "CreateResult",
    "LifecycleContext",
    "LifecycleError",
    "MigrationResult",
    "ProvisioningError",
    "create",
    "drop",
    "export",
    "migrate",
    "provision",
    "register",
    "seed_demo",
    "set_status",
    "verify_export",
]
