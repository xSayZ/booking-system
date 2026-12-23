"""Security baseline: authorization and tenant isolation.

Known holes are marked xfail(strict=True) and tracked in docs/ROADMAP.md (none left here:
P0-2's tenant leak is fixed). Being strict, the suite fails as soon as a hole is fixed, which
forces the fix to remove the marker and turn the test into a regression guard.
"""

import pytest

from app.models import Location
from tests.conftest import auth_header

pytestmark = pytest.mark.integration


async def test_health(client):
    r = await client.get("/api/health")
    assert r.status_code == 200


async def test_unauthenticated_requests_are_rejected(client, make_tenant):
    tenant = await make_tenant()
    r = await client.get("/api/bookings", headers={"Host": tenant.host})
    assert r.status_code in (401, 403)


async def test_non_admin_cannot_read_admin_booking_queue(client, make_tenant, make_user):
    tenant = await make_tenant()
    user = await make_user(tenant)
    r = await client.get("/api/admin/bookings", headers=auth_header(user, tenant))
    assert r.status_code == 403


async def test_non_admin_cannot_create_rooms(client, make_tenant, make_user):
    tenant = await make_tenant()
    user = await make_user(tenant)
    r = await client.post(
        "/api/admin/rooms",
        headers=auth_header(user, tenant),
        json={"name": "Sim lab 1", "location_id": str(tenant.location.id)},
    )
    assert r.status_code == 403


async def test_users_only_see_their_own_tenants_locations(client, make_tenant, make_user, registry):
    """Two tenants, two databases: A's user on A's host sees only A's database."""
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    tenant_b.db.add(Location(name="B annex", active=True))
    await tenant_b.db.commit()
    user_a = await make_user(tenant_a)

    r = await client.get("/api/locations", headers=auth_header(user_a, tenant_a))

    assert r.status_code == 200
    assert [loc["id"] for loc in r.json()] == [str(tenant_a.location.id)]
    assert registry.created == [tenant_a.database.db_name]
