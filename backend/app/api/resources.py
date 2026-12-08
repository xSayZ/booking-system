from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, require_role
from app.models.resource import Resource
from app.models.user import User
from app.tenancy.resolver import ResolvedTenant, get_tenant

router = APIRouter(tags=["resources"])


class ResourceCreate(BaseModel):
    # No instance_id: set server-side from the resolved tenant (extra fields are ignored).
    name: str
    location_id: UUID
    category: str | None = None
    pool_size: int = 1
    booking_mode: str = "pooled"
    portable: bool = False


class ResourceResponse(BaseModel):
    id: UUID
    name: str
    location_id: UUID
    instance_id: UUID
    category: str | None
    pool_size: int
    booking_mode: str
    portable: bool
    active: bool

    class Config:
        from_attributes = True


class ResourceBulkCreate(BaseModel):
    resources: list[ResourceCreate]


class ResourceBulkDelete(BaseModel):
    ids: list[UUID]


@router.get("/api/resources", response_model=list[ResourceResponse])
async def get_resources(
    location_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Resource).where(
            Resource.location_id == location_id,
            Resource.active,
        )
    )
    return result.scalars().all()


@router.get("/api/resources/{resource_id}", response_model=ResourceResponse)
async def get_resource(
    resource_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Resource).where(Resource.id == resource_id))
    resource = result.scalar_one_or_none()

    if not resource:
        raise HTTPException(status_code=404, detail="Resource not found")

    return resource


@router.post("/api/admin/resources", response_model=ResourceResponse)
async def create_resource(
    payload: ResourceCreate,
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    resource = Resource(**payload.model_dump(), instance_id=tenant.id)
    db.add(resource)
    await db.commit()
    await db.refresh(resource)
    return resource


@router.post("/api/admin/resources/bulk", response_model=list[ResourceResponse])
async def create_resources_bulk(
    payload: ResourceBulkCreate,
    tenant: ResolvedTenant = Depends(get_tenant),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    resources = [Resource(**r.model_dump(), instance_id=tenant.id) for r in payload.resources]
    db.add_all(resources)
    await db.commit()
    for resource in resources:
        await db.refresh(resource)
    return resources


@router.delete("/api/admin/resources/bulk")
async def delete_resources_bulk(
    payload: ResourceBulkDelete,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    result = await db.execute(select(Resource).where(Resource.id.in_(payload.ids)))
    resources = result.scalars().all()

    for resource in resources:
        resource.active = False  # Soft delete — never hard delete

    await db.commit()
    return {"deleted": len(resources)}


@router.patch("/api/admin/resources/{resource_id}/restore", response_model=ResourceResponse)
async def restore_resource(
    resource_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    result = await db.execute(select(Resource).where(Resource.id == resource_id))
    resource = result.scalar_one_or_none()

    if not resource:
        raise HTTPException(status_code=404, detail="Resource not found")

    resource.active = True
    await db.commit()
    await db.refresh(resource)
    return resource
