import uuid

from sqlalchemy import ARRAY, Boolean, Column, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import UUID

from app.core.database import Base


class Room(Base):
    __tablename__ = "rooms"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    instance_id = Column(UUID(as_uuid=True), nullable=False)
    location_id = Column(UUID(as_uuid=True), ForeignKey("locations.id"), nullable=False)
    name = Column(String, nullable=False)
    capacity = Column(Integer)
    floor = Column(String)
    address_detail = Column(String)
    equipment = Column(ARRAY(String))
    images = Column(ARRAY(String))
    wiki_slug = Column(String)
    display_token = Column(String, unique=True)
    display_enabled = Column(Boolean, default=False)
    attendance_required = Column(Boolean, default=False)
    attendance_reminder_days = Column(Integer, default=3)
    active = Column(Boolean, default=True)
