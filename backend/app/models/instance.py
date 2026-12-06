from sqlalchemy import ARRAY, Boolean, CheckConstraint, Column, Enum, Integer, String

from app.core.database import Base


class InstanceConfig(Base):
    """This tenant's settings: a single row (the database is the tenant, ADR 0001 §9)."""

    __tablename__ = "instance_config"
    __table_args__ = (CheckConstraint("id = 1", name="ck_instance_config_single_row"),)

    id = Column(Integer, primary_key=True, autoincrement=False, default=1, server_default="1")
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
