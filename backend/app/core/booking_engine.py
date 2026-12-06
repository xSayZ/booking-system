from datetime import UTC, date, datetime, time
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import has_role
from app.models.bookable_window import BookableWindow
from app.models.booking import Booking
from app.models.location import Location
from app.models.resource import Resource
from app.models.room import Room
from app.models.user import User


def lock_key(tenant_id: UUID, entity_id: UUID, start: datetime, end: datetime) -> str:
    """Redis lock key for a slot, prefixed with the tenant (ADR 0001)."""
    return f"t:{tenant_id}:lock:{entity_id}:{start.isoformat()}:{end.isoformat()}"


async def get_tenant_booking(db: AsyncSession, tenant_id: UUID, booking_id: UUID) -> Booking:
    """Load a booking of the resolved tenant, or 404.

    Interim guard for the shared database (P0-2a): stops an admin from acting on another
    tenant's booking by UUID. Becomes redundant once each tenant has its own DB (P0-2b).
    """
    result = await db.execute(
        select(Booking).where(Booking.id == booking_id, Booking.instance_id == tenant_id)
    )
    booking = result.scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")
    return booking


_ENTITY_MODELS = {"room": Room, "resource": Resource}


async def require_tenant_entity(
    db: AsyncSession,
    tenant_id: UUID,
    entity_id: UUID,
    entity_type: str,
    location_id: UUID | None = None,
) -> None:
    """404 unless the entity (and its location) belongs to the resolved tenant.

    Required because lock keys are tenant-prefixed: without this, two tenants could take
    different locks for the same entity and double-book it. If `location_id` is given, the
    entity must be at that location. Interim (shared DB, P0-2a); redundant from P0-2b.
    """
    model = _ENTITY_MODELS.get(entity_type)
    if model is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    query = (
        select(model.id)
        .join(Location, Location.id == model.location_id)
        .where(
            model.id == entity_id,
            model.instance_id == tenant_id,
            Location.instance_id == tenant_id,
        )
    )
    if location_id is not None:
        query = query.where(model.location_id == location_id)
    if (await db.execute(query)).scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Entity not found")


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


async def get_matching_window(
    db: AsyncSession,
    entity_id: UUID,
    entity_type: str,
    booking_date: date,
    start_time: time,
    end_time: time,
) -> BookableWindow | None:
    """
    Find a bookable window that exactly matches the requested
    start_time and end_time on the given date.
    """
    day_of_week = booking_date.weekday()

    result = await db.execute(
        select(BookableWindow).where(
            BookableWindow.entity_id == entity_id,
            BookableWindow.entity_type == entity_type,
            BookableWindow.start_time == start_time,
            BookableWindow.end_time == end_time,
        )
    )
    windows = result.scalars().all()

    for window in windows:
        if window.day_of_week and day_of_week not in window.day_of_week:
            continue
        if window.valid_from and booking_date < window.valid_from:
            continue
        if window.valid_until and booking_date > window.valid_until:
            continue
        if window.blackout_dates and booking_date in window.blackout_dates:
            continue
        return window

    return None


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
    # 0. The entity and location must be this tenant's (the lock below is tenant-scoped).
    await require_tenant_entity(db, tenant_id, entity_id, entity_type, location_id)

    # 1. Validate window BEFORE acquiring lock (read-only, safe outside lock)
    window = await get_matching_window(
        db,
        entity_id=entity_id,
        entity_type=entity_type,
        booking_date=start_time.date(),
        start_time=start_time.time(),
        end_time=end_time.time(),
    )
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
            instance_id=tenant_id,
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
        await db.commit()
        await db.refresh(booking)

    return booking


async def cancel_booking(
    db: AsyncSession,
    tenant_id: UUID,
    booking_id: UUID,
    cancelled_by: User,
    reason: str,
    send_email: bool = False,
) -> Booking:
    booking = await get_tenant_booking(db, tenant_id, booking_id)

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

    # TODO: if send_email and is_admin — send cancellation email to user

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

    booking = await get_tenant_booking(db, tenant_id, booking_id)

    if booking.status == "cancelled":
        raise HTTPException(status_code=400, detail="Cannot modify a cancelled booking")

    start = new_start_time or booking.start_time
    end = new_end_time or booking.end_time
    entity_id = new_entity_id or booking.entity_id
    entity_type = new_entity_type or booking.entity_type

    if new_entity_id or new_entity_type:
        # Moving to another entity: it must be this tenant's (the lock is tenant-scoped).
        await require_tenant_entity(db, tenant_id, entity_id, entity_type)

    time_changed = new_start_time or new_end_time or new_entity_id

    if time_changed:
        window = await get_matching_window(
            db,
            entity_id=entity_id,
            entity_type=entity_type,
            booking_date=start.date(),
            start_time=start.time(),
            end_time=end.time(),
        )
        if not window:
            raise HTTPException(
                status_code=400,
                detail="New time does not match any available booking window",
            )

        lock = redis.lock(lock_key(tenant_id, entity_id, start, end), timeout=10)

        async with lock:
            if await _has_conflict(db, entity_id, start, end, booking.id):
                raise HTTPException(
                    status_code=409,
                    detail="New time slot is already booked",
                )

            booking.start_time = start
            booking.end_time = end
            booking.entity_id = entity_id
            booking.entity_type = entity_type

    # Apply metadata changes regardless of which branch ran
    if new_title is not None:
        booking.title = new_title
    if new_notes is not None:
        booking.notes = new_notes
    if new_entity_type is not None:
        booking.entity_type = new_entity_type

    booking.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(booking)

    return booking
