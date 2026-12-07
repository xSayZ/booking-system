import calendar
from datetime import UTC, date, datetime, tzinfo
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timezones import entity_timezone, local_days_utc, slot_utc
from app.models.bookable_window import BookableWindow
from app.models.booking import Booking


def windows_for_day(
    all_windows: list[BookableWindow],
    day: date,
) -> list[BookableWindow]:
    """The windows that apply on local `day` (weekday, validity range, blackout dates)."""
    day_of_week = day.weekday()
    valid = []
    for w in all_windows:
        if w.day_of_week and day_of_week not in w.day_of_week:
            continue
        if w.valid_from and day < w.valid_from:
            continue
        if w.valid_until and day > w.valid_until:
            continue
        if w.blackout_dates and day in w.blackout_dates:
            continue
        valid.append(w)
    return valid


def bookable_slot(
    day: date, window: BookableWindow, tz: tzinfo
) -> tuple[datetime, datetime] | None:
    """The window's aware UTC slot on local `day`, or None if it's empty or inverted there.

    That happens for a window inside the spring-forward gap (02:00–03:00 Stockholm on the
    last Sunday of March becomes 01:00Z–01:00Z) and for overnight windows (not supported).
    A window only partly inside the gap is clipped to its existing part (`local_to_utc`):
    02:30–04:00 that day is 03:00–04:00 local, 01:00Z–02:00Z.
    Such a slot must never be bookable: the overlap check can't see a zero-length range.
    """
    start, end = slot_utc(day, window.start_time, window.end_time, tz)
    return (start, end) if end > start else None


def _day_status(
    valid_windows: list[BookableWindow],
    booked_slots: set[tuple[datetime, datetime]],
    day: date,
    tz: tzinfo = UTC,
) -> str:
    """`booked_slots` are aware (start, end) pairs; window times are wall-clock in `tz`.

    A window whose slot is empty or inverted on `day` (e.g. inside the spring-forward gap)
    isn't bookable that day, so it doesn't count (see `bookable_slot`).
    """
    slots = [s for w in valid_windows if (s := bookable_slot(day, w, tz)) is not None]
    if not slots:
        return "grey"

    booked_count = sum(1 for s in slots if s in booked_slots)

    if booked_count == 0:
        return "green"
    if booked_count == len(slots):
        return "red"
    return "yellow"


async def get_day_status(
    db: AsyncSession,
    entity_id: UUID,
    entity_type: str,
    day: date,
) -> str:
    """
    Returns the status of a single (location-local) day for a given entity.
    grey   — no bookable windows defined for this day
    green  — windows exist, zero bookings
    yellow — windows exist, some bookings but not all slots taken
    red    — all windows fully booked
    """
    tz = await entity_timezone(db, entity_id, entity_type)
    windows, booked_slots = await _fetch_windows_and_bookings(
        db, entity_id, entity_type, day, day, tz
    )
    valid = windows_for_day(windows, day)
    return _day_status(valid, booked_slots, day, tz)


async def get_month_availability(
    db: AsyncSession,
    entity_id: UUID,
    entity_type: str,
    year: int,
    month: int,
) -> dict[str, str]:
    """
    Returns availability status for every (location-local) day in a month.
    """
    days_in_month = calendar.monthrange(year, month)[1]
    first_day = date(year, month, 1)
    last_day = date(year, month, days_in_month)

    tz = await entity_timezone(db, entity_id, entity_type)
    windows, booked_slots = await _fetch_windows_and_bookings(
        db, entity_id, entity_type, first_day, last_day, tz
    )

    result = {}
    for day_num in range(1, days_in_month + 1):
        day = date(year, month, day_num)
        valid = windows_for_day(windows, day)
        result[day.isoformat()] = _day_status(valid, booked_slots, day, tz)
    return result


async def _fetch_windows_and_bookings(
    db: AsyncSession,
    entity_id: UUID,
    entity_type: str,
    start_date: date,
    end_date: date,
    tz: tzinfo,
) -> tuple[list[BookableWindow], set[tuple[datetime, datetime]]]:
    """Batch-fetch windows and confirmed bookings for local days `start_date`..`end_date`."""

    # 1) All windows for this entity (one query)
    rows = await db.execute(
        select(BookableWindow).where(
            BookableWindow.entity_id == entity_id,
            BookableWindow.entity_type == entity_type,
        )
    )
    windows = rows.scalars().all()

    # 2) All confirmed bookings starting on those local days (one query, aware UTC bounds)
    range_start, range_end = local_days_utc(start_date, end_date, tz)

    rows = await db.execute(
        select(Booking.start_time, Booking.end_time).where(
            Booking.entity_id == entity_id,
            Booking.status == "confirmed",
            Booking.start_time >= range_start,
            Booking.start_time < range_end,
        )
    )
    booked_slots = {(r.start_time.astimezone(UTC), r.end_time.astimezone(UTC)) for r in rows.all()}

    return windows, booked_slots
