# Import all models here so Alembic can discover them
from app.models.instance import InstanceConfig
from app.models.location import Location
from app.models.user import User
from app.models.room import Room
from app.models.resource import Resource
from app.models.booking import Booking
from app.models.bookable_window import BookableWindow

from app.core.database import Base

__all__ = ["InstanceConfig", "Location", "User", "Room", "Resource", "Booking", "BookableWindow", "Base"]