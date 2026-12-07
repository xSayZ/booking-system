"""P0-1 role-based authorization (ADR 0002): admin routes and booking cancellation."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.routing import APIRoute, iter_route_contexts

from app.main import app
from app.models import Booking
from tests.conftest import auth_header

pytestmark = pytest.mark.integration

# iter_route_contexts expands include_router() entries; plain `app.routes` no longer does.
ADMIN_ROUTES = sorted(
    (method, route.path)
    for route in iter_route_contexts(app.routes)
    if isinstance(route.original_route, APIRoute) and route.path.startswith("/api/admin/")
    for method in route.methods
)


def test_admin_routes_are_enumerated():
    # An empty list would silently skip the parametrized tests below.
    assert len(ADMIN_ROUTES) >= 10


def _concrete(path: str) -> str:
    """Fill every {param} with a random UUID (all admin path params are UUIDs)."""
    parts = [str(uuid.uuid4()) if p.startswith("{") else p for p in path.split("/")]
    return "/".join(parts)


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
async def test_plain_user_gets_403_on_every_admin_route(
    client, make_tenant, make_user, method, path
):
    tenant = await make_tenant()
    user = await make_user(tenant)
    r = await client.request(method, _concrete(path), headers=auth_header(user, tenant), json={})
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
    tenant = await make_tenant()
    admin = await make_user(tenant, is_admin=role == "admin", is_super_admin=role == "super_admin")
    r = await client.get("/api/admin/bookings", headers=auth_header(admin, tenant))
    assert r.status_code == 200
    assert r.json() == []


async def test_admin_can_create_room(client, make_tenant, make_user):
    tenant = await make_tenant()
    admin = await make_user(tenant, is_admin=True)
    r = await client.post(
        "/api/admin/rooms",
        headers=auth_header(admin, tenant),
        json={"name": "Sim lab 1", "location_id": str(tenant.location.id)},
    )
    assert r.status_code == 200
    assert r.json()["name"] == "Sim lab 1"


@pytest.fixture
def make_booking():
    async def _make(owner, tenant) -> Booking:
        start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
        booking = Booking(
            location_id=tenant.location.id,
            entity_id=uuid.uuid4(),
            entity_type="room",
            booked_by=owner.id,
            start_time=start,
            end_time=start + timedelta(hours=1),
            status="confirmed",
            created_at=datetime.now(UTC),
        )
        tenant.db.add(booking)
        await tenant.db.commit()
        return booking

    return _make


async def _cancel(client, booking_id, user, tenant):
    return await client.request(
        "DELETE",
        f"/api/bookings/{booking_id}",
        headers=auth_header(user, tenant),
        json={"reason": "test"},
    )


async def test_owner_can_cancel_own_booking(client, make_tenant, make_user, make_booking):
    tenant = await make_tenant()
    owner = await make_user(tenant)
    booking = await make_booking(owner, tenant)

    r = await _cancel(client, booking.id, owner, tenant)

    assert r.status_code == 200
    await tenant.db.refresh(booking)
    assert booking.status == "cancelled"
    assert booking.cancelled_by == owner.id


async def test_admin_can_cancel_someone_elses_booking(client, make_tenant, make_user, make_booking):
    tenant = await make_tenant()
    owner = await make_user(tenant)
    admin = await make_user(tenant, is_admin=True)
    booking = await make_booking(owner, tenant)

    r = await _cancel(client, booking.id, admin, tenant)

    assert r.status_code == 200
    await tenant.db.refresh(booking)
    assert booking.status == "cancelled"
    assert booking.cancelled_by == admin.id


async def test_other_user_cannot_cancel_booking(client, make_tenant, make_user, make_booking):
    tenant = await make_tenant()
    owner = await make_user(tenant)
    other = await make_user(tenant)
    booking = await make_booking(owner, tenant)

    r = await _cancel(client, booking.id, other, tenant)

    assert r.status_code == 403
    await tenant.db.refresh(booking)
    assert booking.status == "confirmed"
