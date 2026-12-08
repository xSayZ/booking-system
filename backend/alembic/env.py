"""Alembic environment for TENANT databases (one schema, one history, N databases; ADR 0001).

Which database is migrated, in order of precedence:
1. `config.attributes["tenant_url"]`: set by `app.tenancy.provisioning` (programmatic).
2. `alembic -x tenant=<slug> ...`: looks the tenant up in the control plane
   (CONTROL_DATABASE_URL) and connects as the tenant's own role (TENANT_DB_* settings).
3. DATABASE_URL: the dev/default database only. P0-2c replaces this with
   `python -m app.tenancy migrate --all`, and then a bare `alembic upgrade` should refuse.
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
        from app.tenancy.control_db import CONTROL_DATABASE_URL
        from app.tenancy.credentials import (
            HmacTenantCredentials,
            load_tenant_db_settings,
            tenant_db_url,
        )
        from app.tenancy.provisioning import lookup_tenant_database

        settings = load_tenant_db_settings()
        db = lookup_tenant_database(CONTROL_DATABASE_URL, slug)
        credentials = HmacTenantCredentials(settings.master_secret)
        return tenant_db_url(db, settings, credentials, drivername="postgresql+psycopg2")
    return os.environ.get(
        "DATABASE_URL", "postgresql+asyncpg://booking:booking@db:5432/booking"
    ).replace("postgresql+asyncpg", "postgresql+psycopg2")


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
