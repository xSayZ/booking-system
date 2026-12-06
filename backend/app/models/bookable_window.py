import uuid

from sqlalchemy import ARRAY, Column, Date, Enum, ForeignKey, Integer, Time
from sqlalchemy.dialects.postgresql import UUID

from app.core.database import Base


class BookableWindow(Base):
    __tablename__ = "bookable_windows"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    entity_id = Column(UUID(as_uuid=True), nullable=False)
    entity_type = Column(Enum("room", "resource", name="window_entity_type_enum"), nullable=False)
    location_id = Column(UUID(as_uuid=True), ForeignKey("locations.id"), nullable=False)
    day_of_week = Column(ARRAY(Integer), nullable=True)  # 0=Mon 6=Sun, null = all days
    start_time = Column(Time, nullable=False)
    end_time = Column(Time, nullable=False)
    valid_from = Column(Date, nullable=True)
    valid_until = Column(Date, nullable=True)
    blackout_dates = Column(ARRAY(Date), nullable=True)
    created_by = Column(UUID(as_uuid=True), nullable=True)
