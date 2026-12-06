import uuid

from sqlalchemy import ARRAY, Boolean, Column, Enum, ForeignKey, String
from sqlalchemy.dialects.postgresql import UUID

from app.core.database import Base


class User(Base):
    __tablename__ = "users"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    instance_id = Column(UUID(as_uuid=True), nullable=False)
    email = Column(String, nullable=False)
    name = Column(String)
    email_verified = Column(Boolean, default=False)
    auth_method = Column(Enum("magic_link", "password", name="user_auth_method_enum"))
    password_hash = Column(String)
    default_location_id = Column(UUID(as_uuid=True), ForeignKey("locations.id"))
    accessible_location_ids = Column(ARRAY(UUID(as_uuid=True)))
    locale = Column(String)
    department = Column(String)
    verksamhet = Column(String)
    phone = Column(String)
    is_admin = Column(Boolean, default=False)
    is_super_admin = Column(Boolean, default=False)
