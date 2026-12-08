from datetime import date, time
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, require_role
from app.models.bookable_window import BookableWindow
from app.models.user import User

# Admin-only router (ADR 0002).
router = APIRouter(tags=["windows"], dependencies=[Depends(require_role("admin"))])


class WindowCreate(BaseModel):
    entity_id: UUID
    entity_type: str
    location_id: UUID
    day_of_week: list[int] | None = None
    start_time: time
    end_time: time
    valid_from: date | None = None
    valid_until: date | None = None
    blackout_dates: list[date] | None = None

    @model_validator(mode="after")
    def _end_after_start(self):
        # Window times are wall-clock in the location's timezone (P0-5): no offsets.
        if self.start_time.tzinfo is not None or self.end_time.tzinfo is not None:
            raise ValueError("window times are local wall-clock times, without a UTC offset")
        # Overnight windows (22:00–06:00) aren't supported: their slot would be inverted.
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time (overnight windows unsupported)")
        return self


class WindowResponse(BaseModel):
    id: UUID
    entity_id: UUID
    entity_type: str
    location_id: UUID
    day_of_week: list[int] | None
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
