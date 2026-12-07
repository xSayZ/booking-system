"""tenant schema baseline (P0-4): squashes the pre-production history

Revision ID: 0001_tenant_baseline
Revises:
Create Date: 2026-12-07

Replaces the 11 revisions up to and including `d2b0_drop_instance_id`; the schema it creates
is identical to theirs (same tables, columns, constraint names and enum types). A tenant
database still stamped `d2b0_drop_instance_id` is restamped to this revision by
`python -m app.tenancy migrate` (see RETIRED_TENANT_REVISIONS in app/tenancy/provisioning.py).

Hard rule 4: every enum type is created explicitly in upgrade() and dropped in downgrade(),
so `downgrade base` leaves an empty schema and `upgrade head` works again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_tenant_baseline"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _enum(name: str, *values: str) -> postgresql.ENUM:
    # create_type=False: created/dropped explicitly below, not as a side effect of a table.
    return postgresql.ENUM(*values, name=name, create_type=False)


AUTH_METHOD = _enum("auth_method_enum", "magic_link", "password", "both")
REG_MODE = _enum("reg_mode_enum", "closed", "domain_locked", "open")
USER_AUTH_METHOD = _enum("user_auth_method_enum", "magic_link", "password")
BOOKING_MODE = _enum("booking_mode_enum", "pooled", "individual")
ENTITY_TYPE = _enum("entity_type_enum", "room", "resource")
BOOKING_STATUS = _enum("booking_status_enum", "confirmed", "cancelled")
ADMIN_STATUS = _enum("admin_status_enum", "pending_review", "acknowledged", "flagged")
WINDOW_ENTITY_TYPE = _enum("window_entity_type_enum", "room", "resource")

ENUMS = (
    AUTH_METHOD,
    REG_MODE,
    USER_AUTH_METHOD,
    BOOKING_MODE,
    ENTITY_TYPE,
    BOOKING_STATUS,
    ADMIN_STATUS,
    WINDOW_ENTITY_TYPE,
)


def upgrade() -> None:
    bind = op.get_bind()
    for enum in ENUMS:
        enum.create(bind, checkfirst=False)

    # Column order follows the retired history (e.g. `instance_config.id` last), so a
    # database built by it and one built by this baseline dump to identical schemas.
    op.create_table(
        "instance_config",
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("base_url", sa.String(), nullable=True),
        sa.Column("auth_method", AUTH_METHOD, nullable=True),
        sa.Column("registration_mode", REG_MODE, nullable=True),
        sa.Column("allowed_domains", sa.ARRAY(sa.String()), nullable=True),
        sa.Column("smtp_host", sa.String(), nullable=True),
        sa.Column("smtp_port", sa.Integer(), nullable=True),
        sa.Column("smtp_user", sa.String(), nullable=True),
        sa.Column("smtp_from", sa.String(), nullable=True),
        sa.Column("default_locale", sa.String(), nullable=True),
        sa.Column("timezone", sa.String(), nullable=True),
        sa.Column("first_boot_complete", sa.Boolean(), nullable=True),
        sa.Column("attendance_reminder_days", sa.Integer(), nullable=True),
        sa.Column("id", sa.Integer(), server_default="1", autoincrement=False, nullable=False),
        sa.CheckConstraint("id = 1", name="ck_instance_config_single_row"),
        sa.PrimaryKeyConstraint("id", name="instance_config_pkey"),
    )
    op.create_table(
        "locations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("address", sa.String(), nullable=True),
        sa.Column("timezone", sa.String(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("email_verified", sa.Boolean(), nullable=True),
        sa.Column("auth_method", USER_AUTH_METHOD, nullable=True),
        sa.Column("password_hash", sa.String(), nullable=True),
        sa.Column("default_location_id", sa.UUID(), nullable=True),
        sa.Column("accessible_location_ids", sa.ARRAY(sa.UUID()), nullable=True),
        sa.Column("locale", sa.String(), nullable=True),
        sa.Column("department", sa.String(), nullable=True),
        sa.Column("verksamhet", sa.String(), nullable=True),
        sa.Column("phone", sa.String(), nullable=True),
        sa.Column("is_admin", sa.Boolean(), nullable=True),
        sa.Column("is_super_admin", sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(["default_location_id"], ["locations.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "rooms",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("location_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=True),
        sa.Column("floor", sa.String(), nullable=True),
        sa.Column("address_detail", sa.String(), nullable=True),
        sa.Column("equipment", sa.ARRAY(sa.String()), nullable=True),
        sa.Column("images", sa.ARRAY(sa.String()), nullable=True),
        sa.Column("wiki_slug", sa.String(), nullable=True),
        sa.Column("display_token", sa.String(), nullable=True),
        sa.Column("display_enabled", sa.Boolean(), nullable=True),
        sa.Column("attendance_reminder_days", sa.Integer(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=True),
        sa.Column("attendance_required", sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("display_token"),
    )
    op.create_table(
        "resources",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("location_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("category", sa.String(), nullable=True),
        sa.Column("pool_size", sa.Integer(), nullable=True),
        sa.Column("booking_mode", BOOKING_MODE, nullable=True),
        sa.Column("portable", sa.Boolean(), nullable=True),
        sa.Column("images", sa.ARRAY(sa.String()), nullable=True),
        sa.Column("wiki_slug", sa.String(), nullable=True),
        sa.Column("display_token", sa.String(), nullable=True),
        sa.Column("display_enabled", sa.Boolean(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("display_token"),
    )
    op.create_table(
        "bookable_windows",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.Column("entity_type", WINDOW_ENTITY_TYPE, nullable=False),
        sa.Column("location_id", sa.UUID(), nullable=False),
        sa.Column("day_of_week", sa.ARRAY(sa.Integer()), nullable=True),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("blackout_dates", sa.ARRAY(sa.Date()), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "bookings",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("location_id", sa.UUID(), nullable=False),
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.Column("entity_type", ENTITY_TYPE, nullable=False),
        sa.Column("unit_id", sa.UUID(), nullable=True),
        sa.Column("booked_by", sa.UUID(), nullable=False),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("title", sa.String(), nullable=True),
        sa.Column("notes", sa.String(), nullable=True),
        sa.Column("booking_group_id", sa.UUID(), nullable=True),
        sa.Column("session_id", sa.UUID(), nullable=True),
        sa.Column("status", BOOKING_STATUS, nullable=True),
        sa.Column("admin_status", ADMIN_STATUS, nullable=True),
        sa.Column("cancelled_by", sa.UUID(), nullable=True),
        sa.Column("cancel_reason", sa.String(), nullable=True),
        sa.Column("override_by", sa.UUID(), nullable=True),
        sa.Column("override_reason", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["booked_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    # Reverse order of creation (foreign keys), then the enum types the tables used.
    for table in (
        "bookings",
        "bookable_windows",
        "resources",
        "rooms",
        "users",
        "locations",
        "instance_config",
    ):
        op.drop_table(table)
    bind = op.get_bind()
    for enum in reversed(ENUMS):
        enum.drop(bind, checkfirst=False)
