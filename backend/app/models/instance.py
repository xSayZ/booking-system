import uuid

from sqlalchemy import ARRAY, Boolean, Column, Enum, Integer, String
from sqlalchemy.dialects.postgresql import UUID

from app.core.database import Base


class InstanceConfig(Base):
    __tablename__ = "instance_config"

    instance_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String, nullable=False)
    base_url = Column(String)
    auth_method = Column(
        Enum("magic_link", "password", "both", name="auth_method_enum"), default="magic_link"
    )
    registration_mode = Column(
        Enum("closed", "domain_locked", "open", name="reg_mode_enum"), default="domain_locked"
    )
    allowed_domains = Column(ARRAY(String))
    smtp_host = Column(String)
    smtp_port = Column(Integer)
    smtp_user = Column(String)
    smtp_from = Column(String)
    default_locale = Column(String, default="sv")
    timezone = Column(String, default="Europe/Stockholm")
    first_boot_complete = Column(Boolean, default=False)
    attendance_reminder_days = Column(Integer, default=3)
