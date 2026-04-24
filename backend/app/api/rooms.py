from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel
from uuid import UUID
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.room import Room
from app.models.user import User

router = APIRouter(tags=["rooms"])


class RoomCreate(BaseModel):
    name: str
    location_id: UUID
    instance_id: UUID
    capacity: Optional[int] = None
    floor: Optional[str] = None
    address_detail: Optional[str] = None
    equipment: Optional[list[str]] = None
    attendance_required: Optional[bool] = False


class RoomResponse(BaseModel):
    id: UUID
    name: str
    location_id: UUID
    instance_id: UUID
    capacity: Optional[int]
    floor: Optional[str]
    address_detail: Optional[str]
    equipment: Optional[list[str]]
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
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    room = Room(**payload.model_dump())
    db.add(room)
    await db.commit()
    await db.refresh(room)
    return room