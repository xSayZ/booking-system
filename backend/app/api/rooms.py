from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, require_role
from app.models.room import Room
from app.models.user import User
from app.tenancy.resolver import ResolvedTenant, get_tenant

router = APIRouter(tags=["rooms"])


class RoomCreate(BaseModel):
    # No instance_id: set server-side from the resolved tenant (extra fields are ignored).
    name: str
    location_id: UUID
    capacity: int | None = None
    floor: str | None = None
    address_detail: str | None = None
    equipment: list[str] | None = None
    attendance_required: bool | None = False


class RoomResponse(BaseModel):
    id: UUID
    name: str
    location_id: UUID
    instance_id: UUID
    capacity: int | None
    floor: str | None
    address_detail: str | None
    equipment: list[str] | None
    attendance_required: bool
    active: bool

    class Config:
        from_attributes = True


@router.get("/api/rooms", response_model=list[RoomResponse])
async def get_rooms(
    location_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Room).where(
            Room.location_id == location_id,
            Room.active,
        )
    )
    return result.scalars().all()


@router.get("/api/rooms/{room_id}", response_model=RoomResponse)
async def get_room(
    room_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Room).where(Room.id == room_id))
    room = result.scalar_one_or_none()

    if not room:
        raise HTTPException(status_code=404, detail="Room not found")

    return room


@router.post("/api/admin/rooms", response_model=RoomResponse)
async def create_room(
    payload: RoomCreate,
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    room = Room(**payload.model_dump(), instance_id=tenant.id)
    db.add(room)
    await db.commit()
    await db.refresh(room)
    return room
