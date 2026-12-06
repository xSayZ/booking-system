"""Minimal control-plane CLI (P0-2a). The full lifecycle tooling arrives in P0-2c.

    python -m app.tenancy register --slug demo --host demo.localhost --instance-id <uuid>

Idempotent: re-running with the same arguments changes nothing. Output contains IDs only.
"""

import argparse
import asyncio
import sys
import uuid

from sqlalchemy import select

from app.tenancy.control_db import ControlSessionLocal, control_engine
from app.tenancy.models import Tenant, TenantHostname
from app.tenancy.resolver import normalize_host


class RegisterError(Exception):
    pass


async def register(slug: str, hostnames: list[str], tenant_id: uuid.UUID, name: str) -> None:
    normalized = []
    for raw in hostnames:
        host = normalize_host(raw)
        if host is None or host != raw.strip().lower().rstrip("."):
            raise RegisterError(f"invalid hostname (no port, no IP literal): {raw!r}")
        normalized.append(host)

    async with ControlSessionLocal() as session, session.begin():
        tenant = await session.get(Tenant, tenant_id)
        by_slug = (await session.execute(select(Tenant).where(Tenant.slug == slug))).scalar()
        if by_slug is not None and by_slug.id != tenant_id:
            raise RegisterError(f"slug {slug!r} already belongs to tenant {by_slug.id}")
        if tenant is None:
            session.add(Tenant(id=tenant_id, slug=slug, name=name, status="active"))
            print(f"created tenant {tenant_id} ({slug})")
        elif tenant.slug != slug:
            raise RegisterError(f"tenant {tenant_id} already has slug {tenant.slug!r}")
        else:
            print(f"tenant {tenant_id} ({slug}) already registered")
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


async def _main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tenancy")
    sub = parser.add_subparsers(dest="command", required=True)
    reg = sub.add_parser("register", help="register a tenant + hostname(s) for an instance_id")
    reg.add_argument("--slug", required=True)
    reg.add_argument("--host", required=True, action="append", help="repeatable")
    reg.add_argument("--instance-id", required=True, type=uuid.UUID)
    reg.add_argument("--name", help="display name (defaults to the slug)")
    args = parser.parse_args(argv)

    try:
        await register(args.slug, args.host, args.instance_id, args.name or args.slug)
    except RegisterError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        await control_engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
