from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel
from uuid import UUID
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.location import Location
from app.models.user import User

router = APIRouter(tags=["locations"])

class LocationResponse(BaseModel):
    id: UUID
    instance_id: UUID
    name: str
    address: Optional[str]
    timezone: Optional[str]
    active: bool

    class Config:
        from_attributes = True

class LocationCreate(BaseModel):
    name: str
    address: Optional[str] = None
    timezone: Optional[str] = None

@router.get("/api/locations", response_model=list[LocationResponse])
async def get_locations(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Location).where(Location.active).order_by(Location.name)
    )
    return result.scalars().all()

@router.post("/api/admin/locations", response_model=LocationResponse)
async def create_location(
    payload: LocationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    import os
    instance_id = os.environ.get("INSTANCE_ID", "b0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11")
    location = Location(
        instance_id=instance_id,
        name=payload.name,
        address=payload.address,
        timezone=payload.timezone,
    )
    db.add(location)
    await db.commit()
    await db.refresh(location)
    return location
