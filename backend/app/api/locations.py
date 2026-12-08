from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, require_role
from app.models.location import Location
from app.models.user import User
from app.tenancy.resolver import ResolvedTenant, get_tenant

router = APIRouter(tags=["locations"])


class LocationResponse(BaseModel):
    id: UUID
    instance_id: UUID
    name: str
    address: str | None
    timezone: str | None
    active: bool

    class Config:
        from_attributes = True


class LocationCreate(BaseModel):
    name: str
    address: str | None = None
    timezone: str | None = None


@router.get("/api/locations", response_model=list[LocationResponse])
async def get_locations(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Location).where(Location.active).order_by(Location.name))
    return result.scalars().all()


@router.post("/api/admin/locations", response_model=LocationResponse)
async def create_location(
    payload: LocationCreate,
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    location = Location(
        instance_id=tenant.id,
        name=payload.name,
        address=payload.address,
        timezone=payload.timezone,
    )
    db.add(location)
    await db.commit()
    await db.refresh(location)
    return location
