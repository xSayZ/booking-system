"""Minimal control-plane CLI. The full lifecycle tooling arrives in P0-2c.

    python -m app.tenancy register --slug demo --host demo.localhost --tenant-id <uuid>
    python -m app.tenancy provision --slug demo [--revision head]

`register` maps a tenant and its hostname(s) and records its database name and role
(default `tenant_<slug>`). `provision` creates that role and database and migrates it
(needs TENANT_ADMIN_DATABASE_URL and TENANT_DB_MASTER_SECRET). Both are idempotent.
Output contains IDs and identifiers only.
"""

import argparse
import asyncio
import sys
import uuid

from sqlalchemy import make_url, select

from app.tenancy.control_db import CONTROL_DATABASE_URL, ControlSessionLocal, control_engine
from app.tenancy.credentials import (
    HmacTenantCredentials,
    TenantConfigError,
    TenantDatabase,
    load_tenant_db_settings,
)
from app.tenancy.models import Tenant, TenantHostname
from app.tenancy.provisioning import (
    ProvisioningError,
    admin_database_url,
    check_identifier,
    default_db_identifier,
    provision_tenant_database,
)
from app.tenancy.resolver import normalize_host


class RegisterError(Exception):
    pass


async def register(
    slug: str,
    hostnames: list[str],
    tenant_id: uuid.UUID,
    name: str,
    db_name: str | None = None,
    db_role: str | None = None,
) -> None:
    normalized = []
    for raw in hostnames:
        host = normalize_host(raw)
        if host is None or host != raw.strip().lower().rstrip("."):
            raise RegisterError(f"invalid hostname (no port, no IP literal): {raw!r}")
        normalized.append(host)
    try:
        db_name = check_identifier(db_name) if db_name else default_db_identifier(slug)
        db_role = check_identifier(db_role) if db_role else default_db_identifier(slug)
    except ProvisioningError as exc:
        raise RegisterError(str(exc)) from exc

    async with ControlSessionLocal() as session, session.begin():
        tenant = await session.get(Tenant, tenant_id)
        by_slug = (await session.execute(select(Tenant).where(Tenant.slug == slug))).scalar()
        if by_slug is not None and by_slug.id != tenant_id:
            raise RegisterError(f"slug {slug!r} already belongs to tenant {by_slug.id}")
        if tenant is None:
            session.add(
                Tenant(
                    id=tenant_id,
                    slug=slug,
                    name=name,
                    status="active",
                    db_name=db_name,
                    db_role=db_role,
                )
            )
            print(f"created tenant {tenant_id} ({slug}, db {db_name}, role {db_role})")
        elif tenant.slug != slug:
            raise RegisterError(f"tenant {tenant_id} already has slug {tenant.slug!r}")
        else:
            print(f"tenant {tenant_id} ({slug}) already registered (db {tenant.db_name})")
        await session.flush()

        for host in normalized:
            existing = await session.get(TenantHostname, host)
            if existing is None:
                session.add(TenantHostname(hostname=host, tenant_id=tenant_id))
                print(f"mapped {host} -> {tenant_id}")
            elif existing.tenant_id != tenant_id:
                raise RegisterError(f"hostname {host} already belongs to {existing.tenant_id}")
            else:
                print(f"{host} already mapped")


async def provision(slug: str, revision: str) -> None:
    async with ControlSessionLocal() as session:
        tenant = (await session.execute(select(Tenant).where(Tenant.slug == slug))).scalar()
    if tenant is None:
        raise RegisterError(f"no tenant with slug {slug!r}; register it first")
    db = TenantDatabase(
        tenant_id=tenant.id, db_name=tenant.db_name, db_role=tenant.db_role, db_host=tenant.db_host
    )
    settings = load_tenant_db_settings()
    await asyncio.to_thread(
        provision_tenant_database,
        db,
        admin_url=admin_database_url(),
        settings=settings,
        credentials=HmacTenantCredentials(settings.master_secret),
        revision=revision,
        # Tenant roles must not be able to connect to the control plane (ADR 0001 §4).
        non_tenant_databases=[make_url(CONTROL_DATABASE_URL).database],
    )
    print(f"provisioned {db.db_name} (role {db.db_role}) for tenant {tenant.id} at {revision}")


async def _main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tenancy")
    sub = parser.add_subparsers(dest="command", required=True)
    reg = sub.add_parser("register", help="register a tenant, its hostname(s) and database")
    reg.add_argument("--slug", required=True)
    reg.add_argument("--host", required=True, action="append", help="repeatable")
    reg.add_argument(
        "--tenant-id", "--instance-id", dest="tenant_id", required=True, type=uuid.UUID
    )
    reg.add_argument("--name", help="display name (defaults to the slug)")
    reg.add_argument("--db-name", help="database name (default tenant_<slug>)")
    reg.add_argument("--db-role", help="login role (default tenant_<slug>)")
    prov = sub.add_parser("provision", help="create the tenant's DB + role and migrate it")
    prov.add_argument("--slug", required=True)
    prov.add_argument("--revision", default="head", help="tenant schema revision (default head)")
    args = parser.parse_args(argv)

    try:
        if args.command == "register":
            await register(
                args.slug,
                args.host,
                args.tenant_id,
                args.name or args.slug,
                args.db_name,
                args.db_role,
            )
        else:
            await provision(args.slug, args.revision)
    except (RegisterError, ProvisioningError, TenantConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        await control_engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
