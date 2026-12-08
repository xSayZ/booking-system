"""Alembic environment for TENANT databases (one schema, one history, N databases; ADR 0001).

Which database is migrated, in order of precedence:
1. `config.attributes["tenant_url"]`: set by `app.tenancy.provisioning` (programmatic).
2. `alembic -x tenant=<slug> ...`: looks the tenant up in the control plane
   (CONTROL_ADMIN_DATABASE_URL, else CONTROL_DATABASE_URL) and connects as the tenant's own
   role (TENANT_DB_* settings).
3. A bare `alembic ...`: only with APP_ENV=development and an explicit DATABASE_URL (a
   scratch database, e.g. for `alembic revision --autogenerate`). Anywhere else it refuses:
   use `python -m app.tenancy migrate --all` or `-x tenant=<slug>`.
"""

import os
import sys
from logging.config import fileConfig

from sqlalchemy import create_engine, pool

from alembic import context

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.core.database import Base
from app.models import *  # noqa

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url():
    url = config.attributes.get("tenant_url")
    if url is not None:
        return url
    slug = context.get_x_argument(as_dictionary=True).get("tenant")
    if slug:
        from app.tenancy.credentials import (
            HmacTenantCredentials,
            load_tenant_db_settings,
            tenant_db_url,
        )
        from app.tenancy.provisioning import control_admin_url, lookup_tenant_database

        settings = load_tenant_db_settings()
        db = lookup_tenant_database(control_admin_url(), slug)
        credentials = HmacTenantCredentials(settings.master_secret)
        return tenant_db_url(db, settings, credentials, drivername="postgresql+psycopg2")
    from app.core.config import get_settings

    settings = get_settings()
    url = settings.database_url
    if settings.app_env != "development" or not url:
        raise RuntimeError(
            "Refusing a bare `alembic` run: tenant databases are migrated with "
            "`python -m app.tenancy migrate --all` (or `alembic -x tenant=<slug> ...`). "
            "A bare run needs APP_ENV=development and an explicit DATABASE_URL."
        )
    return url.replace("postgresql+asyncpg", "postgresql+psycopg2")


DATABASE_URL = _database_url()


def run_migrations_offline() -> None:
    context.configure(
        url=DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(DATABASE_URL, poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
