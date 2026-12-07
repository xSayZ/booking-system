"""P0-10: double-booking is refused by the database too (exclusion constraint, ADR 0005), and
the loose ends found around it: admin moves, the calendar endpoint's input, DST gaps."""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, time

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.core import booking_engine
from app.models import BookableWindow, Booking, Location, Resource, Room
from app.models.booking import BOOKING_OVERLAP_CONSTRAINT
from tests.conftest import FakeRedis, auth_header

integration = pytest.mark.integration

# Location timezone is UTC in `make_tenant`, so window times are UTC times.
DAY = "2027-01-18"
SLOT = (f"{DAY}T08:00:00Z", f"{DAY}T10:00:00Z")
PARALLEL = 20


class LockingRedis(FakeRedis):
    """FakeRedis whose `lock` really excludes (per key, in this event loop), like Redis."""

    def __init__(self) -> None:
        super().__init__()
        self._locks: dict[str, asyncio.Lock] = {}

    def lock(self, key: str, timeout: float | None = None) -> asyncio.Lock:
        self.lock_keys.append(key)
        return self._locks.setdefault(key, asyncio.Lock())


async def _room(tenant, *windows: tuple[time, time], location: Location | None = None) -> Room:
    location = location or tenant.location
    room = Room(name="Room", location_id=location.id)
    tenant.db.add(room)
    await tenant.db.flush()
    for start, end in windows or ((time(8), time(10)),):
        tenant.db.add(
            BookableWindow(
                entity_id=room.id,
                entity_type="room",
                location_id=location.id,
                start_time=start,
                end_time=end,
            )
        )
    await tenant.db.commit()
    return room


def _body(room, tenant, start: str, end: str) -> dict:
    return {
        "entity_id": str(room.id),
        "entity_type": "room",
        "location_id": str(room.location_id),
        "start_time": start,
        "end_time": end,
    }


async def _confirmed(tenant, room) -> int:
    return (
        await tenant.db.execute(
            select(func.count())
            .select_from(Booking)
            .where(Booking.entity_id == room.id, Booking.status == "confirmed")
        )
    ).scalar_one()


def _no_overlap_check(monkeypatch) -> None:
    """Bypass the engine's own overlap check: only the database can refuse now."""

    async def _never(*args, **kwargs) -> bool:
        return False

    monkeypatch.setattr(booking_engine, "_has_conflict", _never)


async def _parallel(client, h, body) -> list[int]:
    responses = await asyncio.gather(
        *(client.post("/api/bookings", headers=h, json=body) for _ in range(PARALLEL))
    )
    return sorted(r.status_code for r in responses)


# --------------------------------------------------------------------------- concurrency


@integration
async def test_parallel_requests_for_one_slot_make_exactly_one_booking(
    client, make_tenant, make_user, monkeypatch
):
    """The acceptance test: with the lock working as in production."""
    from app.api import bookings as bookings_api

    monkeypatch.setattr(bookings_api, "redis_client", LockingRedis())
    tenant = await make_tenant()
    user = await make_user(tenant)
    room = await _room(tenant)

    codes = await _parallel(client, auth_header(user, tenant), _body(room, tenant, *SLOT))
    assert codes == [200] + [409] * (PARALLEL - 1)
    assert await _confirmed(tenant, room) == 1


@integration
async def test_the_database_alone_prevents_double_booking(
    client, make_tenant, make_user, fake_redis, monkeypatch, caplog
):
    """No lock (`fake_redis`'s lock excludes nothing) and no overlap check: the exclusion
    constraint still lets exactly one through, and the rest get the same 409, not a 500."""
    _no_overlap_check(monkeypatch)
    tenant = await make_tenant()
    user = await make_user(tenant, email="person.name@example.org")
    room = await _room(tenant)

    with caplog.at_level(logging.DEBUG):
        codes = await _parallel(client, auth_header(user, tenant), _body(room, tenant, *SLOT))
    assert codes == [200] + [409] * (PARALLEL - 1)
    assert await _confirmed(tenant, room) == 1

    logged = [r.getMessage() for r in caplog.records if r.name == "app.core.booking_engine"]
    assert logged and set(logged) == {
        f"overlapping booking for entity {room.id} refused by the database"
    }
    everything = "\n".join(r.getMessage() for r in caplog.records)
    assert "person.name" not in everything


@integration
async def test_overlapping_different_slots_are_refused_by_the_database(
    client, make_tenant, make_user, fake_redis, monkeypatch
):
    """Two windows that overlap (08–10, 09–11) have different lock keys, so the lock never
    serialised them; the constraint compares time ranges. Back-to-back and cancelled
    bookings don't conflict."""
    _no_overlap_check(monkeypatch)
    tenant = await make_tenant()
    user = await make_user(tenant)
    room = await _room(tenant, (time(8), time(10)), (time(9), time(11)), (time(10), time(12)))
    h = auth_header(user, tenant)

    r = await client.post("/api/bookings", headers=h, json=_body(room, tenant, *SLOT))
    assert r.status_code == 200, r.text
    first = r.json()["id"]
    overlapping = (f"{DAY}T09:00:00Z", f"{DAY}T11:00:00Z")
    r = await client.post("/api/bookings", headers=h, json=_body(room, tenant, *overlapping))
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "This time slot is already booked"
    adjacent = (f"{DAY}T10:00:00Z", f"{DAY}T12:00:00Z")
    r = await client.post("/api/bookings", headers=h, json=_body(room, tenant, *adjacent))
    assert r.status_code == 200, r.text

    r = await client.request(
        "DELETE", f"/api/bookings/{first}", headers=h, json={"reason": "not needed"}
    )
    assert r.status_code == 200, r.text
    # 09–11 now overlaps only the 10–12 booking.
    r = await client.post("/api/bookings", headers=h, json=_body(room, tenant, *SLOT))
    assert r.status_code == 200, r.text


@integration
async def test_constraint_exists_with_the_models_name(make_tenant, make_user):
    tenant = await make_tenant()
    user = await make_user(tenant)
    room = await _room(tenant)
    start, end = datetime(2027, 1, 18, 8, tzinfo=UTC), datetime(2027, 1, 18, 10, tzinfo=UTC)
    # Plain values: a rollback expires the ORM objects.
    location_id, room_id, user_id = tenant.location.id, room.id, user.id

    def booking(status: str = "confirmed", **kw) -> Booking:
        values = dict(
            location_id=location_id,
            entity_id=room_id,
            entity_type="room",
            booked_by=user_id,
            start_time=start,
            end_time=end,
            status=status,
            created_at=datetime.now(UTC),
        )
        return Booking(**(values | kw))

    tenant.db.add(booking())
    await tenant.db.commit()
    # The same entity ID as a resource is another entity: no conflict.
    tenant.db.add_all([booking("cancelled"), booking(entity_type="resource")])
    await tenant.db.commit()

    tenant.db.add(booking())
    with pytest.raises(IntegrityError) as caught:
        await tenant.db.commit()
    await tenant.db.rollback()
    assert booking_engine.is_overlap_violation(caught.value)
    assert BOOKING_OVERLAP_CONSTRAINT in str(caught.value)

    # Another integrity error (here a foreign key) is not mistaken for an overlap.
    tenant.db.add(booking(booked_by=uuid.uuid4(), start_time=end, end_time=end.replace(hour=11)))
    with pytest.raises(IntegrityError) as caught:
        await tenant.db.commit()
    await tenant.db.rollback()
    assert not booking_engine.is_overlap_violation(caught.value)


# --------------------------------------------------------------------------- admin modify


async def _book(client, h, room, tenant, slot=SLOT) -> str:
    r = await client.post("/api/bookings", headers=h, json=_body(room, tenant, *slot))
    assert r.status_code == 200, r.text
    return r.json()["id"]


@integration
async def test_admin_move_to_another_location_moves_the_booking(
    client, make_tenant, make_user, fake_redis
):
    tenant = await make_tenant()
    admin = await make_user(tenant, is_admin=True)
    h = auth_header(admin, tenant)
    room = await _room(tenant)
    elsewhere = Location(name="Elsewhere", timezone="UTC", active=True)
    tenant.db.add(elsewhere)
    await tenant.db.commit()
    other_room = await _room(tenant, location=elsewhere)
    booking_id = await _book(client, h, room, tenant)

    r = await client.patch(
        f"/api/admin/bookings/{booking_id}", headers=h, json={"entity_id": str(other_room.id)}
    )
    assert r.status_code == 200, r.text
    assert r.json()["location_id"] == str(elsewhere.id)
    stored = await tenant.db.get(Booking, uuid.UUID(booking_id), populate_existing=True)
    assert (stored.entity_id, stored.location_id) == (other_room.id, elsewhere.id)


@integration
async def test_admin_change_of_entity_type_alone_revalidates_the_window(
    client, make_tenant, make_user, fake_redis
):
    tenant = await make_tenant()
    admin = await make_user(tenant, is_admin=True)
    h = auth_header(admin, tenant)
    room = await _room(tenant)
    booking_id = await _book(client, h, room, tenant)
    # A resource with the room's ID (IDs are per table) but no windows at all.
    tenant.db.add(Resource(id=room.id, name="Resource", location_id=tenant.location.id))
    await tenant.db.commit()

    r = await client.patch(
        f"/api/admin/bookings/{booking_id}", headers=h, json={"entity_type": "resource"}
    )
    assert r.status_code == 400, r.text
    stored = await tenant.db.get(Booking, uuid.UUID(booking_id), populate_existing=True)
    assert stored.entity_type == "room"

    # With a matching window it's allowed.
    tenant.db.add(
        BookableWindow(
            entity_id=room.id,
            entity_type="resource",
            location_id=tenant.location.id,
            start_time=time(8),
            end_time=time(10),
        )
    )
    await tenant.db.commit()
    r = await client.patch(
        f"/api/admin/bookings/{booking_id}", headers=h, json={"entity_type": "resource"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["entity_type"] == "resource"


@integration
async def test_admin_move_onto_a_booked_slot_is_a_409_from_the_database_too(
    client, make_tenant, make_user, fake_redis, monkeypatch
):
    tenant = await make_tenant()
    admin = await make_user(tenant, is_admin=True)
    h = auth_header(admin, tenant)
    room = await _room(tenant, (time(8), time(10)), (time(10), time(12)))
    await _book(client, h, room, tenant)
    later = await _book(client, h, room, tenant, (f"{DAY}T10:00:00Z", f"{DAY}T12:00:00Z"))

    _no_overlap_check(monkeypatch)
    r = await client.patch(
        f"/api/admin/bookings/{later}",
        headers=h,
        json={"start_time": SLOT[0], "end_time": SLOT[1], "title": "moved"},
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "New time slot is already booked"
    stored = await tenant.db.get(Booking, uuid.UUID(later), populate_existing=True)
    assert stored.start_time.hour == 10 and stored.title is None


# --------------------------------------------------------------------------- calendar input


@integration
async def test_calendar_validates_its_input(client, make_tenant, make_user):
    tenant = await make_tenant()
    other = await make_tenant("Other")
    user = await make_user(tenant)
    h = auth_header(user, tenant)
    room = await _room(tenant)
    others_room = await _room(other)

    def params(**kw) -> dict:
        return {"entity_id": str(room.id), "entity_type": "room", "year": 2027, "month": 1} | kw

    async def status(**kw) -> int:
        r = await client.get("/api/availability/calendar", headers=h, params=params(**kw))
        return r.status_code

    assert await status() == 200
    for bad in ({"month": 13}, {"month": 0}, {"year": 10000}, {"year": 0}, {"entity_type": "x"}):
        assert await status(**bad) == 422, bad
    assert await status(entity_id=str(uuid.uuid4())) == 404
    assert await status(entity_type="resource") == 404  # the room's ID isn't a resource
    assert await status(entity_id=str(others_room.id)) == 404  # another tenant's room


# --------------------------------------------------------------------------- DST gap

# Stockholm skips 02:00–03:00 local on Sunday 28 March 2027 (01:00Z).
SPRING = "2027-03-28"


@integration
async def test_window_partly_in_the_spring_gap_is_clipped_not_shifted(
    client, make_tenant, make_user, fake_redis
):
    tenant = await make_tenant()
    tenant.location.timezone = "Europe/Stockholm"
    user = await make_user(tenant)
    h = auth_header(user, tenant)
    room = await _room(tenant, (time(2, 30), time(4)))

    # 02:30 doesn't exist: the slot is 03:00–04:00 CEST, not the shifted 03:30–04:00.
    shifted = (f"{SPRING}T01:30:00Z", f"{SPRING}T02:00:00Z")
    r = await client.post("/api/bookings", headers=h, json=_body(room, tenant, *shifted))
    assert r.status_code == 400, r.text
    clipped = (f"{SPRING}T01:00:00Z", f"{SPRING}T02:00:00Z")
    r = await client.post("/api/bookings", headers=h, json=_body(room, tenant, *clipped))
    assert r.status_code == 200, r.text

    r = await client.get(
        "/api/availability/calendar",
        headers=h,
        params={"entity_id": str(room.id), "entity_type": "room", "year": 2027, "month": 3},
    )
    assert r.status_code == 200, r.text
    assert r.json()[SPRING] == "red"
    assert r.json()["2027-03-27"] == "green"


@integration
async def test_migration_head_has_the_constraint(make_tenant):
    tenant = await make_tenant()
    found = (
        await tenant.db.execute(
            text("SELECT contype::text FROM pg_constraint WHERE conname = :n"),
            {"n": BOOKING_OVERLAP_CONSTRAINT},
        )
    ).scalar_one()
    assert found == "x"
