"""Tenant lifecycle CLI (ADR 0001 §7, §10). Runs as the control-plane admin
(CONTROL_ADMIN_DATABASE_URL) and the cluster admin (TENANT_ADMIN_DATABASE_URL[S]).

    python -m app.tenancy create --slug region-x --name "Region X" \\
        --host region-x.example.se --admin-email it@example.org [--admin-name ...] \\
        [--db-host dedicated.cluster.example]       # default cluster: TENANT_DB_HOST
    python -m app.tenancy migrate --all | --tenant <slug> [--revision head|<rev>]
        # a target below the current revision also needs --allow-downgrade (base: dev only)
    python -m app.tenancy suspend --slug <slug>       # activate --slug <slug> to undo
    python -m app.tenancy export --slug <slug> --out <dir>
    python -m app.tenancy drop --slug <slug> --confirm <slug> --export-manifest <dir>/manifest.json
        # suspended tenants only; the export must still match the database exactly
    python -m app.tenancy register / provision ...    # low-level building blocks
    python -m app.tenancy seed-demo --slug demo       # APP_ENV=development only

Every command is idempotent or resumable. Output contains IDs, slugs, hostnames and database
identifiers only: no personal data (the first admin's email is never echoed; exported rows
only go to files) and no secrets. Database errors are reported as class, SQLSTATE and object
names only: Postgres' message text can contain row values. Exit code 1 on any error
(`migrate`: if any tenant failed).
"""

import argparse
import sys
import uuid
from pathlib import Path

import psycopg2
from sqlalchemy.exc import DBAPIError

from app.core.config import ConfigError
from app.tenancy import lifecycle
from app.tenancy.provisioning import ProvisioningError


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.tenancy")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("create", help="register, provision, migrate, first admin, activate")
    p.add_argument("--slug", required=True)
    p.add_argument("--name", required=True, help="the customer's display name")
    p.add_argument("--host", required=True, action="append", help="repeatable")
    p.add_argument("--admin-email", required=True)
    p.add_argument("--admin-name")
    p.add_argument("--tenant-id", type=uuid.UUID, help="default: a new random UUID")
    p.add_argument("--db-host", help="cluster for the tenant's DB (default: TENANT_DB_HOST)")

    p = sub.add_parser("migrate", help="migrate tenant databases, one by one, with a report")
    which = p.add_mutually_exclusive_group(required=True)
    which.add_argument("--all", action="store_true")
    which.add_argument("--tenant", metavar="SLUG")
    p.add_argument("--revision", default="head", help="head (default), -1 or a revision")
    p.add_argument(
        "--allow-downgrade",
        action="store_true",
        help="allow a target below the current revision (destroys data; base, or a -N "
        "reaching it: dev only)",
    )

    for name in ("suspend", "activate"):
        p = sub.add_parser(name, help=f"{name} a tenant (takes effect within 60 s)")
        p.add_argument("--slug", required=True)

    p = sub.add_parser("export", help="exit-plan export: CSV per table + manifest.json")
    p.add_argument("--slug", required=True)
    p.add_argument("--out", required=True, type=Path, help="new or empty directory")

    p = sub.add_parser("drop", help="drop a suspended tenant's database, role and rows")
    p.add_argument("--slug", required=True)
    p.add_argument("--confirm", required=True, metavar="SLUG", help="type the slug again")
    p.add_argument(
        "--export-manifest", type=Path, help="manifest.json of an export taken after suspending"
    )
    p.add_argument("--no-export-i-understand", action="store_true", help="drop without export")

    p = sub.add_parser("register", help="map a tenant + hostnames (no database work)")
    p.add_argument("--slug", required=True)
    p.add_argument("--host", required=True, action="append", help="repeatable")
    p.add_argument("--tenant-id", "--instance-id", dest="tenant_id", required=True, type=uuid.UUID)
    p.add_argument("--name", help="display name (defaults to the slug)")
    p.add_argument("--db-name", help="database name (default tenant_<slug>)")
    p.add_argument("--db-role", help="login role (default tenant_<slug>)")
    p.add_argument("--db-host", help="cluster (default: TENANT_DB_HOST)")

    p = sub.add_parser("provision", help="create/update a registered tenant's DB + role")
    p.add_argument("--slug", required=True)
    p.add_argument("--revision", default="head")

    p = sub.add_parser("seed-demo", help="dev only: demo data for an empty tenant")
    p.add_argument("--slug", required=True)
    return parser


def run(argv: list[str], ctx: lifecycle.LifecycleContext | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        ctx = ctx or lifecycle.LifecycleContext.from_env()
        match args.command:
            case "create":
                lifecycle.create(
                    ctx,
                    args.slug,
                    args.name,
                    args.host,
                    args.admin_email,
                    args.admin_name,
                    args.tenant_id,
                    args.db_host,
                )
            case "migrate":
                results = lifecycle.migrate(
                    ctx,
                    slug=None if args.all else args.tenant,
                    revision=args.revision,
                    allow_downgrade=args.allow_downgrade,
                )
                if not all(r.ok for r in results):
                    return 1
            case "suspend" | "activate":
                status = "suspended" if args.command == "suspend" else "active"
                lifecycle.set_status(ctx, args.slug, status)
            case "export":
                lifecycle.export(ctx, args.slug, args.out)
            case "drop":
                lifecycle.drop(
                    ctx,
                    args.slug,
                    confirm=args.confirm,
                    export_manifest=args.export_manifest,
                    no_export=args.no_export_i_understand,
                )
            case "register":
                lifecycle.register(
                    ctx,
                    args.slug,
                    args.host,
                    args.tenant_id,
                    args.name or args.slug,
                    args.db_name,
                    args.db_role,
                    args.db_host,
                )
            case "provision":
                lifecycle.provision(ctx, args.slug, args.revision)
            case "seed-demo":
                lifecycle.seed_demo(ctx, args.slug)
    except (lifecycle.LifecycleError, ProvisioningError, ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (psycopg2.Error, DBAPIError) as exc:
        # No traceback and no message text: those can carry row values (personal data).
        print(f"error: {lifecycle.describe_error(exc)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
