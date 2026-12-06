"""drop instance_id: each tenant has its own database (P0-2b, ADR 0001 §9)

Revision ID: d2b0_drop_instance_id
Revises: ccf1f1b872e5
Create Date: 2026-12-06

`instance_config` becomes this tenant's single settings row (constant PK `id = 1`).

This is a contract step: app versions before P0-2b write `instance_id` and can't run against
it. Fine while there is no production; from here on, migrations are expand/contract.
Downgrade re-adds `instance_id` as nullable on the data tables (the values are gone), and as
a fresh random primary key on `instance_config`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d2b0_drop_instance_id"
down_revision: str | None = "ccf1f1b872e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DATA_TABLES = ("locations", "users", "rooms", "resources", "bookings")


def upgrade() -> None:
    # A tenant database holds one tenant. Dropping instance_id would irreversibly merge
    # several tenants' rows (users of one could log in on the other): refuse instead.
    op.execute(
        "DO $$ BEGIN "
        "IF (SELECT count(*) FROM instance_config) > 1 THEN "
        "RAISE EXCEPTION 'instance_config has more than one row: split tenants first'; "
        "END IF; "
        "IF (SELECT count(DISTINCT instance_id) FROM ("
        "SELECT instance_id FROM instance_config "
        "UNION ALL SELECT instance_id FROM locations "
        "UNION ALL SELECT instance_id FROM users "
        "UNION ALL SELECT instance_id FROM rooms "
        "UNION ALL SELECT instance_id FROM resources "
        "UNION ALL SELECT instance_id FROM bookings) AS t) > 1 THEN "
        "RAISE EXCEPTION 'rows of more than one instance_id: split tenants first'; "
        "END IF; END $$"
    )
    op.add_column(
        "instance_config",
        sa.Column("id", sa.Integer(), server_default="1", autoincrement=False, nullable=False),
    )
    op.drop_constraint("instance_config_pkey", "instance_config", type_="primary")
    op.drop_column("instance_config", "instance_id")
    op.create_primary_key("instance_config_pkey", "instance_config", ["id"])
    op.create_check_constraint("ck_instance_config_single_row", "instance_config", "id = 1")

    for table in _DATA_TABLES:
        op.drop_column(table, "instance_id")


def downgrade() -> None:
    for table in reversed(_DATA_TABLES):
        op.add_column(table, sa.Column("instance_id", sa.UUID(), nullable=True))

    op.drop_constraint("ck_instance_config_single_row", "instance_config", type_="check")
    op.drop_constraint("instance_config_pkey", "instance_config", type_="primary")
    op.add_column(
        "instance_config",
        sa.Column(
            "instance_id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
    )
    op.alter_column("instance_config", "instance_id", server_default=None)
    op.create_primary_key("instance_config_pkey", "instance_config", ["instance_id"])
    op.drop_column("instance_config", "id")
