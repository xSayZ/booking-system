"""DB-level double-booking guard (P0-10, ADR 0005)

Revision ID: 0002_booking_overlap_guard
Revises: 0001_tenant_baseline
Create Date: 2026-12-07

Adds an exclusion constraint on `bookings`: no two *confirmed* bookings of the same entity
(`entity_type`, `entity_id`) may overlap in time (`tstzrange(start_time, end_time)`, half-open
`[)`, so back-to-back slots are fine). It backs up the Redis lock + overlap check in
`app/core/booking_engine.py`; the engine turns a violation into the same 409.

Pooled resources: the booking engine has never allowed two confirmed bookings of one entity
to overlap, whatever its `booking_mode`/`pool_size` (quantity booking doesn't exist yet), so
the constraint covers every entity. Quantity booking must replace it (expand/contract: add
the narrower constraint, then drop this one). See ADR 0005.

`btree_gist` (for `=` on uuid/enum in a GiST index) is a trusted extension (PG 13+), so the
tenant role, which owns its database, can create it. If this migration created it, it marks
it with a comment and `downgrade()` drops it; one that already existed (e.g. installed by
an operator) is left alone.

Expand step: it only adds a constraint, which the previous app version already respects (it
checks overlaps itself). Fails, changing nothing, if a tenant already has overlapping
confirmed bookings; find them with

    SELECT a.id, b.id FROM bookings a JOIN bookings b
      ON a.entity_type = b.entity_type AND a.entity_id = b.entity_id AND a.id < b.id
     AND tstzrange(a.start_time, a.end_time) && tstzrange(b.start_time, b.end_time)
     WHERE a.status = 'confirmed' AND b.status = 'confirmed';

and cancel one of each pair before migrating again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_booking_overlap_guard"
down_revision: str | None = "0001_tenant_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Same name as `BOOKING_OVERLAP_CONSTRAINT` in app/models/booking.py (the engine matches it).
CONSTRAINT = "bookings_confirmed_no_overlap"
EXTENSION_MARKER = "created by tenant migration 0002_booking_overlap_guard"


def upgrade() -> None:
    bind = op.get_bind()
    installed = bind.execute(
        sa.text("SELECT 1 FROM pg_extension WHERE extname = 'btree_gist'")
    ).scalar()
    if not installed:
        available = bind.execute(
            sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'btree_gist'")
        ).scalar()
        if not available:
            raise RuntimeError(
                "the btree_gist extension is not available on this Postgres server "
                "(contrib not installed, or not allow-listed on a managed cluster)"
            )
        op.execute("CREATE EXTENSION btree_gist")
        op.execute(f"COMMENT ON EXTENSION btree_gist IS '{EXTENSION_MARKER}'")

    inverted = bind.execute(
        sa.text(
            "SELECT count(*) FROM bookings WHERE status = 'confirmed' AND end_time < start_time"
        )
    ).scalar()
    overlapping = bind.execute(
        sa.text(
            "SELECT count(*) FROM bookings a JOIN bookings b"
            " ON a.entity_type = b.entity_type AND a.entity_id = b.entity_id AND a.id < b.id"
            " AND a.start_time < b.end_time AND b.start_time < a.end_time"
            " WHERE a.status = 'confirmed' AND b.status = 'confirmed'"
        )
    ).scalar()
    if inverted or overlapping:
        # Counts only: no booking contents in migration output (hard rule 3).
        raise RuntimeError(
            f"cannot add {CONSTRAINT}: {overlapping} pair(s) of overlapping and {inverted} "
            "inverted confirmed booking(s); see this migration's docstring"
        )

    op.execute(
        f"ALTER TABLE bookings ADD CONSTRAINT {CONSTRAINT} EXCLUDE USING gist "
        "(entity_type WITH =, entity_id WITH =, tstzrange(start_time, end_time) WITH &&) "
        "WHERE (status = 'confirmed')"
    )


def downgrade() -> None:
    op.execute(f"ALTER TABLE bookings DROP CONSTRAINT {CONSTRAINT}")
    comment = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT obj_description(oid, 'pg_extension') FROM pg_extension"
                " WHERE extname = 'btree_gist'"
            )
        )
        .scalar()
    )
    if comment == EXTENSION_MARKER:
        op.execute("DROP EXTENSION btree_gist")
