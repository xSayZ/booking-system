import uuid

from sqlalchemy import ARRAY, Boolean, Column, Enum, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import UUID

from app.core.database import Base


class Resource(Base):
    __tablename__ = "resources"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    instance_id = Column(UUID(as_uuid=True), nullable=False)
    location_id = Column(UUID(as_uuid=True), ForeignKey("locations.id"), nullable=False)
    name = Column(String, nullable=False)
    category = Column(String)
    pool_size = Column(Integer, default=1)
    booking_mode = Column(Enum("pooled", "individual", name="booking_mode_enum"), default="pooled")
    portable = Column(Boolean, default=False)
    images = Column(ARRAY(String))
    wiki_slug = Column(String)
    display_token = Column(String, unique=True)
    display_enabled = Column(Boolean, default=False)
    active = Column(Boolean, default=True)
