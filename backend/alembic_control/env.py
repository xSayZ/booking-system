"""Alembic environment for the CONTROL-PLANE database (not tenant data). See ADR 0001."""

import os
import sys
from logging.config import fileConfig

from sqlalchemy import create_engine, pool

from alembic import context

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.tenancy.models import ControlBase  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = ControlBase.metadata

# Runs as the control-plane admin (it creates tables and the app's read-only role), not as
# the app's runtime `control_app` role.
CONTROL_DATABASE_URL = (
    os.environ.get("CONTROL_ADMIN_DATABASE_URL")
    or os.environ.get(
        "CONTROL_DATABASE_URL", "postgresql+asyncpg://booking:booking@db:5432/booking_control"
    )
).replace("postgresql+asyncpg", "postgresql+psycopg2")


def run_migrations_offline() -> None:
    context.configure(
        url=CONTROL_DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(CONTROL_DATABASE_URL, poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
