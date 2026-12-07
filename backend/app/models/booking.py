import uuid

from sqlalchemy import Column, DateTime, Enum, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID, ExcludeConstraint

from app.core.database import Base

# No two confirmed bookings of one entity may overlap (P0-10, ADR 0005). Created by tenant
# migration 0002_booking_overlap_guard; the booking engine maps a violation to 409.
BOOKING_OVERLAP_CONSTRAINT = "bookings_confirmed_no_overlap"


class Booking(Base):
    __tablename__ = "bookings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    location_id = Column(UUID(as_uuid=True), nullable=False)
    entity_id = Column(UUID(as_uuid=True), nullable=False)
    entity_type = Column(Enum("room", "resource", name="entity_type_enum"), nullable=False)
    unit_id = Column(UUID(as_uuid=True), nullable=True)
    booked_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    start_time = Column(DateTime(timezone=True), nullable=False)
    end_time = Column(DateTime(timezone=True), nullable=False)
    title = Column(String)
    notes = Column(String)
    booking_group_id = Column(UUID(as_uuid=True), nullable=True)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    status = Column(Enum("confirmed", "cancelled", name="booking_status_enum"), default="confirmed")
    admin_status = Column(
        Enum("pending_review", "acknowledged", "flagged", name="admin_status_enum"),
        default="pending_review",
    )
    cancelled_by = Column(UUID(as_uuid=True), nullable=True)
    cancel_reason = Column(String, nullable=True)
    override_by = Column(UUID(as_uuid=True), nullable=True)
    override_reason = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=True)

    # The Column objects above, so the constraint is bound to this table's columns.
    __table_args__ = (
        ExcludeConstraint(
            (entity_type, "="),
            (entity_id, "="),
            (func.tstzrange(start_time, end_time), "&&"),
            name=BOOKING_OVERLAP_CONSTRAINT,
            using="gist",
            where=status == "confirmed",
        ),
    )
