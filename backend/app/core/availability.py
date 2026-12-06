import calendar
from datetime import date, datetime, time
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.bookable_window import BookableWindow
from app.models.booking import Booking


def _windows_for_day(
    all_windows: list[BookableWindow],
    day: date,
) -> list[BookableWindow]:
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


def _day_status(
    valid_windows: list[BookableWindow],
    booked_slots: set[tuple[datetime, datetime]],
    day: date,
) -> str:
    if not valid_windows:
        return "grey"

    booked_count = sum(
        1
        for w in valid_windows
        if (datetime.combine(day, w.start_time), datetime.combine(day, w.end_time)) in booked_slots
    )

    if booked_count == 0:
        return "green"
    if booked_count == len(valid_windows):
        return "red"
    return "yellow"


async def get_day_status(
    db: AsyncSession,
    entity_id: UUID,
    entity_type: str,
    day: date,
) -> str:
    """
    Returns the status of a single day for a given entity.
    grey   — no bookable windows defined for this day
    green  — windows exist, zero bookings
    yellow — windows exist, some bookings but not all slots taken
    red    — all windows fully booked
    """
    windows, booked_slots = await _fetch_windows_and_bookings(
        db,
        entity_id,
        entity_type,
        day,
        day,
    )
    valid = _windows_for_day(windows, day)
    return _day_status(valid, booked_slots, day)


async def get_month_availability(
    db: AsyncSession,
    entity_id: UUID,
    entity_type: str,
    year: int,
    month: int,
) -> dict[str, str]:
    """
    Returns availability status for every day in a month (2 queries total).
    """
    days_in_month = calendar.monthrange(year, month)[1]
    first_day = date(year, month, 1)
    last_day = date(year, month, days_in_month)

    windows, booked_slots = await _fetch_windows_and_bookings(
        db,
        entity_id,
        entity_type,
        first_day,
        last_day,
    )

    result = {}
    for day_num in range(1, days_in_month + 1):
        day = date(year, month, day_num)
        valid = _windows_for_day(windows, day)
        result[day.isoformat()] = _day_status(valid, booked_slots, day)
    return result


async def _fetch_windows_and_bookings(
    db: AsyncSession,
    entity_id: UUID,
    entity_type: str,
    start_date: date,
    end_date: date,
) -> tuple[list[BookableWindow], set[tuple[datetime, datetime]]]:
    """Batch-fetch windows and confirmed bookings for a date range."""

    # 1) All windows for this entity (one query)
    rows = await db.execute(
        select(BookableWindow).where(
            BookableWindow.entity_id == entity_id,
            BookableWindow.entity_type == entity_type,
        )
    )
    windows = rows.scalars().all()

    # 2) All confirmed bookings in the date range (one query)
    range_start = datetime.combine(start_date, time.min)
    range_end = datetime.combine(end_date, time.max)

    rows = await db.execute(
        select(Booking.start_time, Booking.end_time).where(
            Booking.entity_id == entity_id,
            Booking.status == "confirmed",
            Booking.start_time >= range_start,
            Booking.end_time <= range_end,
        )
    )
    booked_slots = {(r.start_time, r.end_time) for r in rows.all()}

    return windows, booked_slots
