import logging
from contextlib import nullcontext
from datetime import UTC, datetime, tzinfo
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.availability import bookable_slot, windows_for_day
from app.core.dependencies import has_role
from app.core.timezones import as_utc, entity_timezone
from app.models.bookable_window import BookableWindow
from app.models.booking import BOOKING_OVERLAP_CONSTRAINT, Booking
from app.models.location import Location
from app.models.resource import Resource
from app.models.room import Room
from app.models.user import User
from app.tenancy.resolver import ResolvedTenant
from app.workers.enqueue import enqueue_booking_cancellation

logger = logging.getLogger(__name__)

# SQLSTATE exclusion_violation.
_EXCLUSION_VIOLATION = "23P01"


def lock_key(tenant_id: UUID, entity_id: UUID, start: datetime, end: datetime) -> str:
    """Redis lock key for a slot, prefixed with the tenant (ADR 0001). Times are in UTC, so
    an instant gets the same key whatever offset it was sent with."""
    start, end = as_utc(start), as_utc(end)
    return f"t:{tenant_id}:lock:{entity_id}:{start.isoformat()}:{end.isoformat()}"


async def get_tenant_booking(db: AsyncSession, booking_id: UUID) -> Booking:
    """Load a booking, or 404. `db` is the resolved tenant's own database (ADR 0001), so
    another tenant's booking ID is simply not found."""
    result = await db.execute(select(Booking).where(Booking.id == booking_id))
    booking = result.scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")
    return booking


_ENTITY_MODELS = {"room": Room, "resource": Resource}


async def require_tenant_entity(
    db: AsyncSession,
    entity_id: UUID,
    entity_type: str,
    location_id: UUID | None = None,
) -> UUID:
    """404 unless the entity of `entity_type` exists (in this tenant's database) with a
    location. If `location_id` is given, the entity must be at that location. Returns the
    entity's location ID."""
    model = _ENTITY_MODELS.get(entity_type)
    if model is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    query = (
        select(model.location_id)
        .join(Location, Location.id == model.location_id)
        .where(model.id == entity_id)
    )
    if location_id is not None:
        query = query.where(model.location_id == location_id)
    found = (await db.execute(query)).scalar_one_or_none()
    if found is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    return found


async def get_active_booking_count(db: AsyncSession, user_id: UUID) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(Booking)
        .where(
            Booking.booked_by == user_id,
            Booking.status == "confirmed",
        )
    )
    return result.scalar_one()


def match_window(
    windows: list[BookableWindow],
    start: datetime,
    end: datetime,
    tz: tzinfo,
) -> BookableWindow | None:
    """The window whose slot is exactly `start`–`end` (aware), or None.

    The local day is the one `start` falls on in `tz`. Slots are built with the same
    `windows_for_day` + `bookable_slot` as availability colouring, so the two always agree.
    Empty or inverted slots (DST gap, overnight) never match.
    """
    start, end = as_utc(start), as_utc(end)
    if end <= start:
        return None
    day = start.astimezone(tz).date()
    for window in windows_for_day(windows, day):
        if bookable_slot(day, window, tz) == (start, end):
            return window
    return None


async def get_matching_window(
    db: AsyncSession,
    entity_id: UUID,
    entity_type: str,
    start: datetime,
    end: datetime,
) -> BookableWindow | None:
    """
    Find a bookable window that exactly matches the requested (aware) start and end,
    in the timezone of the entity's location.
    """
    result = await db.execute(
        select(BookableWindow).where(
            BookableWindow.entity_id == entity_id,
            BookableWindow.entity_type == entity_type,
        )
    )
    windows = list(result.scalars().all())
    tz = await entity_timezone(db, entity_id, entity_type)
    return match_window(windows, start, end, tz)


async def _has_conflict(
    db: AsyncSession,
    entity_id: UUID,
    start_time: datetime,
    end_time: datetime,
    exclude_booking_id: UUID | None = None,
) -> bool:
    """
    Returns True if a confirmed booking overlaps the given range.
    Uses EXISTS — no full row loading.
    """
    conflict_q = select(Booking.id).where(
        Booking.entity_id == entity_id,
        Booking.status == "confirmed",
        Booking.start_time < end_time,
        Booking.end_time > start_time,
    )
    if exclude_booking_id:
        conflict_q = conflict_q.where(Booking.id != exclude_booking_id)

    result = await db.execute(select(exists(conflict_q)))
    return result.scalar()


def is_overlap_violation(exc: IntegrityError) -> bool:
    """True if `exc` is the database refusing an overlapping confirmed booking (the
    `BOOKING_OVERLAP_CONSTRAINT` exclusion constraint, ADR 0005)."""
    orig = exc.orig
    if getattr(orig, "sqlstate", None) != _EXCLUSION_VIOLATION:
        return False
    # asyncpg's own error (the DBAPI adapter's cause) carries the constraint name.
    driver_error = getattr(orig, "__cause__", None)
    return getattr(driver_error, "constraint_name", None) == BOOKING_OVERLAP_CONSTRAINT


async def _commit_or_conflict(db: AsyncSession, entity_id: UUID, detail: str) -> None:
    """Commit; if the overlap constraint refuses it (a concurrent booking won the race past
    the lock and the overlap check), roll back and answer 409 like the overlap check does."""
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if not is_overlap_violation(exc):
            raise
        # The entity ID only: the error's DETAIL (row values) is never logged (hard rule 3).
        logger.info("overlapping booking for entity %s refused by the database", entity_id)
        raise HTTPException(status_code=409, detail=detail) from None


async def create_booking(
    db: AsyncSession,
    redis,
    entity_id: UUID,
    entity_type: str,
    location_id: UUID,
    tenant_id: UUID,
    start_time: datetime,
    end_time: datetime,
    user: User,
    title: str | None = None,
    notes: str | None = None,
) -> Booking:
    # 0. The entity must exist, at this location. Times are aware UTC from here on, so the
    # lock key and the stored values don't depend on the offset the client sent.
    await require_tenant_entity(db, entity_id, entity_type, location_id)
    start_time, end_time = as_utc(start_time), as_utc(end_time)

    # 1. Validate window BEFORE acquiring lock (read-only, safe outside lock)
    window = await get_matching_window(db, entity_id, entity_type, start_time, end_time)
    if not window:
        raise HTTPException(
            status_code=400,
            detail="Selected time does not match any available booking window",
        )

    # 2. Lock, then do ALL mutable checks + insert atomically
    lock = redis.lock(lock_key(tenant_id, entity_id, start_time, end_time), timeout=10)

    async with lock:
        # Booking-limit check inside lock to prevent concurrent over-booking
        active_count = await get_active_booking_count(db, user.id)
        if active_count >= 99:
            raise HTTPException(
                status_code=400,
                detail="Booking limit reached — maximum 99 active bookings",
            )

        if await _has_conflict(db, entity_id, start_time, end_time):
            raise HTTPException(
                status_code=409,
                detail="This time slot is already booked",
            )

        booking = Booking(
            location_id=location_id,
            entity_id=entity_id,
            entity_type=entity_type,
            booked_by=user.id,
            start_time=start_time,
            end_time=end_time,
            title=title,
            notes=notes,
            status="confirmed",
            admin_status="pending_review",
            created_at=datetime.now(UTC),
        )
        db.add(booking)
        await _commit_or_conflict(db, entity_id, "This time slot is already booked")
        await db.refresh(booking)

    return booking


async def cancel_booking(
    db: AsyncSession,
    tenant: ResolvedTenant,
    booking_id: UUID,
    cancelled_by: User,
    reason: str,
    send_email: bool = False,
) -> Booking:
    """Cancel as the owner or an admin. `send_email` (honoured for admins only) queues a
    cancellation email, with the reason, to the booking's owner (ADR 0004)."""
    booking = await get_tenant_booking(db, booking_id)

    if booking.status == "cancelled":
        raise HTTPException(status_code=400, detail="Booking is already cancelled")

    is_owner = booking.booked_by == cancelled_by.id
    is_admin = has_role(cancelled_by, "admin")

    if not is_owner and not is_admin:
        raise HTTPException(status_code=403, detail="Not allowed to cancel this booking")

    booking.status = "cancelled"
    booking.cancelled_by = cancelled_by.id
    booking.cancel_reason = reason
    booking.updated_at = datetime.now(UTC)

    await db.commit()
    await db.refresh(booking)

    if send_email and is_admin:
        await enqueue_booking_cancellation(tenant, booking.id)

    return booking


async def admin_modify_booking(
    db: AsyncSession,
    redis,
    tenant_id: UUID,
    booking_id: UUID,
    admin: User,
    new_start_time: datetime | None = None,
    new_end_time: datetime | None = None,
    new_entity_id: UUID | None = None,
    new_entity_type: str | None = None,
    new_title: str | None = None,
    new_notes: str | None = None,
) -> Booking:
    # Defence in depth (ADR 0002): enforced here too, not only by the route.
    if not has_role(admin, "admin"):
        raise HTTPException(status_code=403, detail="Insufficient permissions")

    booking = await get_tenant_booking(db, booking_id)

    if booking.status == "cancelled":
        raise HTTPException(status_code=400, detail="Cannot modify a cancelled booking")

    start = as_utc(new_start_time or booking.start_time)
    end = as_utc(new_end_time or booking.end_time)
    if end <= start:
        # Only one bound may have changed, so the request schema can't catch this.
        raise HTTPException(status_code=422, detail="end_time must be after start_time")
    entity_id = new_entity_id or booking.entity_id
    entity_type = new_entity_type or booking.entity_type
    location_id = booking.location_id

    entity_changed = new_entity_id is not None or new_entity_type is not None
    if entity_changed:
        # Moving to another entity: it must exist, and the booking follows it to its location.
        location_id = await require_tenant_entity(db, entity_id, entity_type)

    # Any change of time or entity (also the type alone) must match a window of the target,
    # and is checked and committed under the slot's lock (the DB constraint backs it up).
    slot_changed = bool(new_start_time or new_end_time or entity_changed)
    lock = nullcontext()
    if slot_changed:
        window = await get_matching_window(db, entity_id, entity_type, start, end)
        if not window:
            raise HTTPException(
                status_code=400,
                detail="New time does not match any available booking window",
            )
        lock = redis.lock(lock_key(tenant_id, entity_id, start, end), timeout=10)

    async with lock:
        if slot_changed:
            if await _has_conflict(db, entity_id, start, end, booking.id):
                raise HTTPException(
                    status_code=409,
                    detail="New time slot is already booked",
                )
            booking.start_time = start
            booking.end_time = end
            booking.entity_id = entity_id
            booking.entity_type = entity_type
            booking.location_id = location_id

        # Apply metadata changes regardless of which branch ran
        if new_title is not None:
            booking.title = new_title
        if new_notes is not None:
            booking.notes = new_notes

        booking.updated_at = datetime.now(UTC)
        await _commit_or_conflict(db, booking.entity_id, "New time slot is already booked")
    await db.refresh(booking)

    return booking
