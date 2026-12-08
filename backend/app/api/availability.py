from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.availability import get_month_availability
from app.core.booking_engine import require_tenant_entity
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User

router = APIRouter(tags=["availability"])


@router.get("/api/availability/calendar")
async def get_calendar_availability(
    entity_id: UUID,
    entity_type: Literal["room", "resource"],
    # Bounded so date arithmetic can't overflow (a 500): out of range is a 422.
    year: int = Query(ge=2000, le=2100),
    month: int = Query(ge=1, le=12),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # An unknown entity (or one in another tenant's database) is a 404, not an all-grey month.
    await require_tenant_entity(db, entity_id, entity_type)
    return await get_month_availability(
        db=db,
        entity_id=entity_id,
        entity_type=entity_type,
        year=year,
        month=month,
    )
