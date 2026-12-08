from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.booking_engine import (
    admin_modify_booking,
    cancel_booking,
    create_booking,
    get_tenant_booking,
)
from app.core.database import get_db
from app.core.dependencies import get_current_user, require_role
from app.core.redis import redis_client
from app.models.booking import Booking
from app.models.user import User
from app.tenancy.resolver import ResolvedTenant, get_tenant
from app.workers.enqueue import enqueue_booking_confirmation

router = APIRouter(tags=["bookings"])


class BookingCreate(BaseModel):
    # No instance_id: the tenant comes from the Host header, never from the client.
    entity_id: UUID
    entity_type: str
    location_id: UUID
    start_time: AwareDatetime  # an explicit offset is required: naive times are refused
    end_time: AwareDatetime
    title: str | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def _end_after_start(self):
        if self.start_time is not None and self.end_time is not None:
            if self.end_time <= self.start_time:
                raise ValueError("end_time must be after start_time")
        return self


class BookingCancel(BaseModel):
    reason: str
    # Email the owner about it (with the reason). Only honoured when an admin cancels.
    send_email: bool = False


class BookingModify(BaseModel):
    start_time: AwareDatetime | None = None
    end_time: AwareDatetime | None = None
    entity_id: UUID | None = None
    entity_type: str | None = None
    title: str | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def _end_after_start(self):
        if self.start_time is not None and self.end_time is not None:
            if self.end_time <= self.start_time:
                raise ValueError("end_time must be after start_time")
        return self


class BookingResponse(BaseModel):
    id: UUID
    entity_id: UUID
    entity_type: str
    location_id: UUID
    booked_by: UUID
    start_time: datetime
    end_time: datetime
    title: str | None
    notes: str | None
    status: str
    admin_status: str
    created_at: datetime

    class Config:
        from_attributes = True


@router.post("/api/bookings", response_model=BookingResponse)
async def make_booking(
    payload: BookingCreate,
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await create_booking(
        db=db,
        redis=redis_client,
        entity_id=payload.entity_id,
        entity_type=payload.entity_type,
        location_id=payload.location_id,
        tenant_id=tenant.id,
        start_time=payload.start_time,
        end_time=payload.end_time,
        user=current_user,
        title=payload.title,
        notes=payload.notes,
    )


@router.get("/api/bookings", response_model=list[BookingResponse])
async def get_my_bookings(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Booking)
        .where(
            Booking.booked_by == current_user.id,
            Booking.status == "confirmed",
        )
        .order_by(Booking.start_time)
    )
    return result.scalars().all()


@router.get("/api/bookings/{booking_id}", response_model=BookingResponse)
async def get_booking(
    booking_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Booking).where(Booking.id == booking_id))
    booking = result.scalar_one_or_none()

    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    if booking.booked_by != current_user.id:
        raise HTTPException(status_code=403, detail="Not your booking")

    return booking


@router.delete("/api/bookings/{booking_id}")
async def cancel_my_booking(
    booking_id: UUID,
    payload: BookingCancel,
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    booking = await cancel_booking(
        db=db,
        tenant=tenant,
        booking_id=booking_id,
        cancelled_by=current_user,
        reason=payload.reason,
        send_email=payload.send_email,
    )
    return {"cancelled": True, "booking_id": str(booking.id)}


@router.patch("/api/admin/bookings/{booking_id}")
async def modify_booking(
    booking_id: UUID,
    payload: BookingModify,
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    booking = await admin_modify_booking(
        db=db,
        redis=redis_client,
        tenant_id=tenant.id,
        booking_id=booking_id,
        admin=current_user,
        new_start_time=payload.start_time,
        new_end_time=payload.end_time,
        new_entity_id=payload.entity_id,
        new_entity_type=payload.entity_type,
        new_title=payload.title,
        new_notes=payload.notes,
    )
    return booking


@router.patch("/api/admin/bookings/{booking_id}/acknowledge")
async def acknowledge_booking(
    booking_id: UUID,
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    booking = await get_tenant_booking(db, booking_id)
    already_acknowledged = booking.admin_status == "acknowledged"

    booking.admin_status = "acknowledged"
    booking.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(booking)

    # Tell the owner their booking is reviewed and confirmed (queued, ADR 0004), once:
    # acknowledging again (a double click, a retry) sends nothing.
    if not already_acknowledged:
        await enqueue_booking_confirmation(tenant, booking.id)

    return {"acknowledged": True, "booking_id": str(booking.id)}


@router.patch("/api/admin/bookings/{booking_id}/flag")
async def flag_booking(
    booking_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    booking = await get_tenant_booking(db, booking_id)

    booking.admin_status = "flagged"
    booking.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(booking)

    return {"flagged": True, "booking_id": str(booking.id)}
