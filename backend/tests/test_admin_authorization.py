"""P0-1 role-based authorization (ADR 0002): admin routes and booking cancellation."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.routing import APIRoute

from app.main import app
from app.models import Booking
from tests.conftest import auth_header

pytestmark = pytest.mark.integration

ADMIN_ROUTES = sorted(
    (method, route.path)
    for route in app.routes
    if isinstance(route, APIRoute) and route.path.startswith("/api/admin/")
    for method in route.methods
)


def _concrete(path: str) -> str:
    """Fill every {param} with a random UUID (all admin path params are UUIDs)."""
    parts = [str(uuid.uuid4()) if p.startswith("{") else p for p in path.split("/")]
    return "/".join(parts)


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
async def test_plain_user_gets_403_on_every_admin_route(
    client, make_tenant, make_user, method, path
):
    instance_id, _ = await make_tenant()
    user = await make_user(instance_id)
    r = await client.request(method, _concrete(path), headers=auth_header(user), json={})
    assert r.status_code == 403


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
async def test_unauthenticated_request_rejected_on_every_admin_route(
    client, make_tenant, method, path
):
    tenant = await make_tenant()
    r = await client.request(method, _concrete(path), headers={"Host": tenant.host}, json={})
    assert r.status_code in (401, 403)


@pytest.mark.parametrize("role", ["admin", "super_admin"])
async def test_admin_can_read_admin_booking_queue(client, make_tenant, make_user, role):
    instance_id, _ = await make_tenant()
    admin = await make_user(
        instance_id, is_admin=role == "admin", is_super_admin=role == "super_admin"
    )
    r = await client.get("/api/admin/bookings", headers=auth_header(admin))
    assert r.status_code == 200
    assert r.json() == []


async def test_admin_can_create_room(client, make_tenant, make_user):
    instance_id, location = await make_tenant()
    admin = await make_user(instance_id, is_admin=True)
    r = await client.post(
        "/api/admin/rooms",
        headers=auth_header(admin),
        json={
            "name": "Sim lab 1",
            "location_id": str(location.id),
            "instance_id": str(instance_id),
        },
    )
    assert r.status_code == 200
    assert r.json()["name"] == "Sim lab 1"


@pytest.fixture
def make_booking(db):
    async def _make(owner, location) -> Booking:
        start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
        booking = Booking(
            instance_id=owner.instance_id,
            location_id=location.id,
            entity_id=uuid.uuid4(),
            entity_type="room",
            booked_by=owner.id,
            start_time=start,
            end_time=start + timedelta(hours=1),
            status="confirmed",
            created_at=datetime.now(UTC),
        )
        db.add(booking)
        await db.commit()
        return booking

    return _make


async def _cancel(client, booking_id, user):
    return await client.request(
        "DELETE",
        f"/api/bookings/{booking_id}",
        headers=auth_header(user),
        json={"reason": "test"},
    )


async def test_owner_can_cancel_own_booking(client, db, make_tenant, make_user, make_booking):
    instance_id, location = await make_tenant()
    owner = await make_user(instance_id)
    booking = await make_booking(owner, location)

    r = await _cancel(client, booking.id, owner)

    assert r.status_code == 200
    await db.refresh(booking)
    assert booking.status == "cancelled"
    assert booking.cancelled_by == owner.id


async def test_admin_can_cancel_someone_elses_booking(
    client, db, make_tenant, make_user, make_booking
):
    instance_id, location = await make_tenant()
    owner = await make_user(instance_id)
    admin = await make_user(instance_id, is_admin=True)
    booking = await make_booking(owner, location)

    r = await _cancel(client, booking.id, admin)

    assert r.status_code == 200
    await db.refresh(booking)
    assert booking.status == "cancelled"
    assert booking.cancelled_by == admin.id


async def test_other_user_cannot_cancel_booking(client, db, make_tenant, make_user, make_booking):
    instance_id, location = await make_tenant()
    owner = await make_user(instance_id)
    other = await make_user(instance_id)
    booking = await make_booking(owner, location)

    r = await _cancel(client, booking.id, other)

    assert r.status_code == 403
    await db.refresh(booking)
    assert booking.status == "confirmed"
