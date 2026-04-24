from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel
from uuid import UUID
from datetime import datetime
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.redis import redis_client
from app.core.booking_engine import create_booking, cancel_booking, admin_modify_booking
from app.models.booking import Booking
from app.models.user import User

router = APIRouter(tags=["bookings"])


class BookingCreate(BaseModel):
    entity_id: UUID
    entity_type: str
    location_id: UUID
    instance_id: UUID
    start_time: datetime
    end_time: datetime
    title: Optional[str] = None
    notes: Optional[str] = None


class BookingCancel(BaseModel):
    reason: str
    send_email: bool = False


class BookingModify(BaseModel):
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    entity_id: Optional[UUID] = None
    entity_type: Optional[str] = None
    title: Optional[str] = None
    notes: Optional[str] = None


class BookingResponse(BaseModel):
    id: UUID
    entity_id: UUID
    entity_type: str
    location_id: UUID
    instance_id: UUID
    booked_by: UUID
    start_time: datetime
    end_time: datetime
    title: Optional[str]
    notes: Optional[str]
    status: str
    admin_status: str
    created_at: datetime

    class Config:
        from_attributes = True


@router.post("/api/bookings", response_model=BookingResponse)
async def make_booking(
    payload: BookingCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await create_booking(
        db=db,
        redis=redis_client,
        entity_id=payload.entity_id,
        entity_type=payload.entity_type,
        location_id=payload.location_id,
        instance_id=payload.instance_id,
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
        select(Booking).where(
            Booking.booked_by == current_user.id,
            Booking.status == "confirmed",
        ).order_by(Booking.start_time)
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
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    booking = await cancel_booking(
        db=db,
        booking_id=booking_id,
        cancelled_by=current_user,
        reason=payload.reason,
    )
    return {"cancelled": True, "booking_id": str(booking.id)}


@router.patch("/api/admin/bookings/{booking_id}")
async def modify_booking(
    booking_id: UUID,
    payload: BookingModify,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # TODO: add proper admin permission check when roles are built
    booking = await admin_modify_booking(
        db=db,
        redis=redis_client,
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
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Booking).where(Booking.id == booking_id))
    booking = result.scalar_one_or_none()

    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    booking.admin_status = "acknowledged"
    booking.updated_at = __import__('datetime').datetime.utcnow()
    await db.commit()
    await db.refresh(booking)

    # TODO: send confirmation email to user

    return {"acknowledged": True, "booking_id": str(booking.id)}


@router.patch("/api/admin/bookings/{booking_id}/flag")
async def flag_booking(
    booking_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Booking).where(Booking.id == booking_id))
    booking = result.scalar_one_or_none()

    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    booking.admin_status = "flagged"
    booking.updated_at = __import__('datetime').datetime.utcnow()
    await db.commit()
    await db.refresh(booking)

    return {"flagged": True, "booking_id": str(booking.id)}