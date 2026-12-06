from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, require_role
from app.models.booking import Booking
from app.models.user import User

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    dependencies=[Depends(require_role("admin"))],
)


class BookingQueueItem(BaseModel):
    id: UUID
    entity_id: UUID
    entity_type: str
    location_id: UUID
    booked_by: UUID
    start_time: datetime
    end_time: datetime
    title: str | None
    status: str
    admin_status: str
    created_at: datetime

    class Config:
        from_attributes = True


@router.get("/bookings", response_model=list[BookingQueueItem])
async def get_admin_booking_queue(
    admin_status: str | None = Query(None),
    entity_type: str | None = Query(None),
    location_id: UUID | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = select(Booking).where(Booking.status == "confirmed")

    if admin_status:
        query = query.where(Booking.admin_status == admin_status)
    if entity_type:
        query = query.where(Booking.entity_type == entity_type)
    if location_id:
        query = query.where(Booking.location_id == location_id)

    query = query.order_by(Booking.created_at.desc())

    result = await db.execute(query)
    return result.scalars().all()


@router.get("/bookings/pending", response_model=list[BookingQueueItem])
async def get_pending_bookings(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Booking)
        .where(
            Booking.status == "confirmed",
            Booking.admin_status == "pending_review",
        )
        .order_by(Booking.created_at.desc())
    )
    return result.scalars().all()


@router.get("/bookings/flagged", response_model=list[BookingQueueItem])
async def get_flagged_bookings(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Booking)
        .where(
            Booking.status == "confirmed",
            Booking.admin_status == "flagged",
        )
        .order_by(Booking.created_at.desc())
    )
    return result.scalars().all()
