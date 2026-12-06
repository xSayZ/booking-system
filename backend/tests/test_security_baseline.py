"""Security baseline: authorization and tenant isolation.

Tests marked xfail(strict=True) describe KNOWN holes tracked in docs/ROADMAP.md.
Because they are strict, the suite fails as soon as a hole is fixed, which forces
the fix to remove the xfail marker and turn the test into a regression guard.
"""

import pytest

from tests.conftest import auth_header

pytestmark = pytest.mark.integration

# Known holes. raises=AssertionError: an unrelated crash must NOT count as "still broken".
KNOWN_P0_1 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="P0-1: admin endpoints have no role check"
)
KNOWN_P0_2 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="P0-2: queries are not scoped to the user's tenant"
)


async def test_health(client):
    r = await client.get("/api/health")
    assert r.status_code == 200


async def test_unauthenticated_requests_are_rejected(client):
    r = await client.get("/api/bookings")
    assert r.status_code in (401, 403)


@KNOWN_P0_1
async def test_non_admin_cannot_read_admin_booking_queue(client, make_tenant, make_user):
    instance_id, _ = await make_tenant()
    user = await make_user(instance_id)
    r = await client.get("/api/admin/bookings", headers=auth_header(user))
    assert r.status_code == 403


@KNOWN_P0_1
async def test_non_admin_cannot_create_rooms(client, make_tenant, make_user):
    instance_id, location = await make_tenant()
    user = await make_user(instance_id)
    r = await client.post(
        "/api/admin/rooms",
        headers=auth_header(user),
        json={
            "name": "Sim lab 1",
            "location_id": str(location.id),
            "instance_id": str(instance_id),
        },
    )
    assert r.status_code == 403


@KNOWN_P0_2
async def test_users_only_see_their_own_tenants_locations(client, make_tenant, make_user):
    tenant_a, loc_a = await make_tenant("A")
    _tenant_b, _loc_b = await make_tenant("B")
    user_a = await make_user(tenant_a)
    r = await client.get("/api/locations", headers=auth_header(user_a))
    assert r.status_code == 200
    assert [loc["id"] for loc in r.json()] == [str(loc_a.id)]
