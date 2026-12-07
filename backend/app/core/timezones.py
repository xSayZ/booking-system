"""Location timezones and slot construction (P0-5).

Bookable windows hold wall-clock times (`time`) in their location's timezone; bookings are
stored as `timestamptz`. Everything in between is tz-aware UTC (hard rule 3): a window's local
times become aware UTC datetimes here, in `slot_utc`, and nowhere else, so availability
colouring and the booking engine always agree on what a slot is.

A location's timezone is `locations.timezone`, falling back to the tenant's
`instance_config.timezone`, falling back to `DEFAULT_TIMEZONE`.
"""

import logging
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.instance import InstanceConfig
from app.models.location import Location
from app.models.resource import Resource
from app.models.room import Room

logger = logging.getLogger(__name__)

# Same default as `InstanceConfig.timezone`.
DEFAULT_TIMEZONE = "Europe/Stockholm"

_ENTITY_MODELS = {"room": Room, "resource": Resource}


def parse_timezone(name: str | None) -> ZoneInfo | None:
    """The IANA zone called `name`, or None if it's empty or unknown."""
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def as_utc(value: datetime) -> datetime:
    """`value` as aware UTC. Naive datetimes are refused, never guessed."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetime: an explicit UTC offset is required")
    return value.astimezone(UTC)


def slot_utc(day: date, start: time, end: time, tz: tzinfo) -> tuple[datetime, datetime]:
    """The aware UTC (start, end) of a window's wall-clock `start`–`end` on local `day` in `tz`.

    Across a DST change the UTC offset (and so the UTC time) differs from day to day. A local
    time that doesn't exist (skipped in spring) or exists twice (repeated in autumn) resolves
    with `fold=0`, i.e. using the offset in force before the change.
    """
    return (
        datetime.combine(day, start, tzinfo=tz).astimezone(UTC),
        datetime.combine(day, end, tzinfo=tz).astimezone(UTC),
    )


def local_days_utc(first: date, last: date, tz: tzinfo) -> tuple[datetime, datetime]:
    """Aware UTC [start, end) covering local days `first`..`last` (inclusive) in `tz`."""
    return (
        datetime.combine(first, time.min, tzinfo=tz).astimezone(UTC),
        datetime.combine(last + timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC),
    )


async def entity_timezone(db: AsyncSession, entity_id: UUID, entity_type: str) -> ZoneInfo:
    """The timezone of the location the room/resource belongs to (see module docstring)."""
    location_tz = None
    model = _ENTITY_MODELS.get(entity_type)
    if model is not None:
        location_tz = (
            await db.execute(
                select(Location.timezone)
                .join(model, model.location_id == Location.id)
                .where(model.id == entity_id)
            )
        ).scalar_one_or_none()
    tz = parse_timezone(location_tz)
    if tz is not None:
        return tz
    if location_tz:
        # IDs only, no names (hard rule 3).
        logger.warning("unknown timezone on the location of %s %s", entity_type, entity_id)

    tenant_tz = (
        await db.execute(select(InstanceConfig.timezone).where(InstanceConfig.id == 1))
    ).scalar_one_or_none()
    tz = parse_timezone(tenant_tz)
    if tz is not None:
        return tz
    if tenant_tz:
        logger.warning("unknown timezone in instance_config")
    return ZoneInfo(DEFAULT_TIMEZONE)
