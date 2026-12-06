from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.availability import get_month_availability
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User

router = APIRouter(tags=["availability"])


@router.get("/api/availability/calendar")
async def get_calendar_availability(
    entity_id: UUID,
    entity_type: str,
    year: int,
    month: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await get_month_availability(
        db=db,
        entity_id=entity_id,
        entity_type=entity_type,
        year=year,
        month=month,
    )
