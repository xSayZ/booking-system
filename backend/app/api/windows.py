from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel
from uuid import UUID
from datetime import time, date
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.bookable_window import BookableWindow
from app.models.user import User

router = APIRouter(tags=["windows"])


class WindowCreate(BaseModel):
    entity_id: UUID
    entity_type: str
    location_id: UUID
    day_of_week: Optional[list[int]] = None
    start_time: time
    end_time: time
    valid_from: Optional[date] = None
    valid_until: Optional[date] = None
    blackout_dates: Optional[list[date]] = None


class WindowResponse(BaseModel):
    id: UUID
    entity_id: UUID
    entity_type: str
    location_id: UUID
    day_of_week: Optional[list[int]]
    start_time: time
    end_time: time

    class Config:
        from_attributes = True


@router.post("/api/admin/windows", response_model=WindowResponse)
async def create_window(
    payload: WindowCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    window = BookableWindow(**payload.model_dump(), created_by=current_user.id)
    db.add(window)
    await db.commit()
    await db.refresh(window)
    return window