"""P0-2a/b: control plane, tenant resolution from the Host header, tokens bound to the
tenant, and one database per tenant (ADR 0001 §1–3)."""

import uuid
from datetime import UTC, datetime, time, timedelta

import jwt
import pytest
from sqlalchemy import select

from app.core import security
from app.core.config import get_settings
from app.models import BookableWindow, Booking, Location, Resource, Room
from app.tenancy.credentials import TenantDatabase
from app.tenancy.models import Tenant
from app.tenancy.resolver import (
    ResolvedTenant,
    TenantResolver,
    normalize_host,
    public_base_url,
)
from tests.conftest import auth_header, token_for

integration = pytest.mark.integration


# --------------------------------------------------------------------------- unit


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("demo.localhost", "demo.localhost"),
        ("Demo.LocalHost:3000", "demo.localhost"),
        ("demo.example.se.", "demo.example.se"),
        ("  region-x.example.se  ", "region-x.example.se"),
        ("", None),
        (None, None),
        ("[::1]:8000", None),
        ("127.0.0.1", None),
        ("10.0.0.1:8000", None),
        ("192.168.1.10.", None),
        ("1.example", "1.example"),
        ("demo.localhost:abc", None),
        ("evil.example/..", None),
        ("-bad.example", None),
        ("a" * 64 + ".example", None),
        ("demo.localhost, other.example", None),
    ],
)
def test_normalize_host(raw, expected):
    assert normalize_host(raw) == expected


def _resolved(slug: str, hostname: str) -> ResolvedTenant:
    tenant_id = uuid.uuid4()
    db = TenantDatabase(tenant_id=tenant_id, db_name=f"tenant_{slug}", db_role=f"tenant_{slug}")
    return ResolvedTenant(id=tenant_id, slug=slug, hostname=hostname, db=db)


class _CountingResolver(TenantResolver):
    def __init__(self, answers: dict[str, ResolvedTenant | None], clock):
        super().__init__(
            session_factory=None,  # type: ignore[arg-type]
            ttl=60,
            max_entries=3,
            max_misses=2,
            clock=clock,
        )
        self.answers = answers
        self.lookups: list[str] = []

    async def _lookup(self, hostname):
        self.lookups.append(hostname)
        return self.answers.get(hostname)


async def test_resolver_caches_hits_and_misses_for_the_ttl():
    now = [1000.0]
    tenant = _resolved("a", "a.example")
    resolver = _CountingResolver({"a.example": tenant}, clock=lambda: now[0])

    assert await resolver.resolve("a.example") == tenant
    assert await resolver.resolve("a.example") == tenant
    assert await resolver.resolve("unknown.example") is None
    assert await resolver.resolve("unknown.example") is None
    assert resolver.lookups == ["a.example", "unknown.example"]

    # After the TTL a suspension (lookup now returns None) takes effect.
    resolver.answers.clear()
    now[0] += 61
    assert await resolver.resolve("a.example") is None
    assert resolver.lookups == ["a.example", "unknown.example", "a.example"]


async def test_resolver_caches_are_bounded():
    hits = {f"t{i}.example": _resolved(f"t{i}", f"t{i}.example") for i in range(10)}
    resolver = _CountingResolver(hits, clock=lambda: 0.0)
    for i in range(10):
        await resolver.resolve(f"t{i}.example")
        await resolver.resolve(f"h{i}.example")
    assert len(resolver._hits) <= 3
    assert len(resolver._misses) <= 2


async def test_unknown_host_flood_does_not_evict_known_tenants():
    tenant = _resolved("a", "a.example")
    resolver = _CountingResolver({"a.example": tenant}, clock=lambda: 0.0)
    await resolver.resolve("a.example")

    for i in range(1000):
        assert await resolver.resolve(f"random-{i}.example") is None

    assert await resolver.resolve("a.example") == tenant
    assert resolver.lookups.count("a.example") == 1  # still served from the hit cache


def test_access_token_carries_only_ids():
    user_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    token = security.create_access_token(user_id=user_id, tenant_id=tenant_id)
    claims = jwt.decode(token, options={"verify_signature": False})
    assert set(claims) == {"user_id", "tid", "exp"}
    assert claims["tid"] == str(tenant_id)


# P0-3: python-jose → PyJWT. Token behaviour must stay identical.


def test_access_token_round_trips_and_expires_after_seven_days():
    user_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    before = datetime.now(UTC)
    claims = security.decode_access_token(
        security.create_access_token(user_id=user_id, tenant_id=tenant_id)
    )
    assert claims is not None
    assert claims["user_id"] == str(user_id)
    assert claims["tid"] == str(tenant_id)
    expected = before + timedelta(minutes=security.ACCESS_TOKEN_EXPIRE_MINUTES)
    assert abs(claims["exp"] - expected.timestamp()) < 5


def _sign(claims: dict, key: str | None = None, algorithm: str | None = None) -> str:
    key = key or get_settings().jwt_secret
    return jwt.encode(claims, key, algorithm=algorithm or security.ALGORITHM)


def test_expired_access_token_is_rejected():
    claims = {"user_id": str(uuid.uuid4()), "tid": str(uuid.uuid4())}
    expired = _sign({**claims, "exp": datetime.now(UTC) - timedelta(seconds=1)})
    assert security.decode_access_token(expired) is None


def _tamper_signature(token: str) -> str:
    header, payload, signature = token.split(".")
    first = "A" if signature[0] != "A" else "B"  # the first char carries 6 full bits
    return f"{header}.{payload}.{first}{signature[1:]}"


@pytest.mark.parametrize(
    "forge",
    [
        pytest.param(
            lambda c: _sign(c, key="wrong-secret-key-0123456789abcdef"),  # gitleaks:allow
            id="wrong-key",
        ),
        pytest.param(lambda c: _sign(c, algorithm="HS512"), id="other-alg"),
        pytest.param(lambda c: jwt.encode(c, None, algorithm="none"), id="alg-none"),
        pytest.param(lambda c: _tamper_signature(_sign(c)), id="tampered-signature"),
        pytest.param(lambda c: "not-a-jwt", id="garbage"),
    ],
)
def test_forged_or_malformed_access_token_is_rejected(forge):
    claims = {
        "user_id": str(uuid.uuid4()),
        "tid": str(uuid.uuid4()),
        "exp": datetime.now(UTC) + timedelta(hours=1),
    }
    assert security.decode_access_token(forge(claims)) is None


def test_public_base_url_uses_resolved_host_and_configured_scheme_port(monkeypatch):
    tenant = _resolved("demo", "demo.localhost")
    monkeypatch.setenv("BASE_URL", "http://localhost:3000")
    get_settings.cache_clear()
    assert public_base_url(tenant) == "http://demo.localhost:3000"
    monkeypatch.setenv("BASE_URL", "https://app.example.se")
    get_settings.cache_clear()
    assert public_base_url(tenant) == "https://demo.localhost"


# --------------------------------------------------------------------------- resolution


@integration
async def test_unknown_host_is_404_on_a_tenant_route(client, make_tenant, make_user, registry):
    tenant = await make_tenant()
    user = await make_user(tenant)
    headers = {**auth_header(user, tenant), "Host": "unknown.example.test"}

    r = await client.get("/api/users/me", headers=headers)

    assert r.status_code == 404
    assert r.json() == {"detail": "Not Found"}
    assert registry.created == []  # no tenant: no database touched


@integration
async def test_missing_or_ip_host_is_404(client):
    for host in ("127.0.0.1:8000", "[::1]", ""):
        r = await client.post(
            "/api/auth/magic-link", headers={"Host": host}, json={"email": "a@example.org"}
        )
        assert r.status_code == 404, host


@integration
async def test_suspended_tenant_is_404(client, make_tenant, make_user, outbox, registry):
    tenant = await make_tenant(status="suspended")
    user = await make_user(tenant)

    r = await client.get("/api/users/me", headers=auth_header(user, tenant))
    assert r.status_code == 404
    assert r.json() == {"detail": "Not Found"}

    r = await client.post(
        "/api/auth/magic-link", headers={"Host": tenant.host}, json={"email": user.email}
    )
    assert r.status_code == 404
    assert outbox == []
    assert registry.created == []


@integration
@pytest.mark.parametrize("host", ["unknown.example.test", "127.0.0.1:8000", "backend:8000"])
async def test_health_and_docs_work_on_any_host(client, host):
    assert (await client.get("/api/health", headers={"Host": host})).status_code == 200
    assert (await client.get("/api/openapi.json", headers={"Host": host})).status_code == 200


@integration
async def test_host_is_case_and_port_insensitive(client, make_tenant, make_user):
    tenant = await make_tenant()
    user = await make_user(tenant)
    headers = {**auth_header(user, tenant), "Host": tenant.host.upper() + ":3000"}
    r = await client.get("/api/users/me", headers=headers)
    assert r.status_code == 200
    assert r.json()["id"] == str(user.id)


# --------------------------------------------------------------------------- tokens


@integration
async def test_token_for_tenant_a_on_tenant_b_host_is_401(client, make_tenant, make_user, registry):
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    user_a = await make_user(tenant_a)

    headers = {**auth_header(user_a, tenant_a), "Host": tenant_b.host}
    r = await client.get("/api/users/me", headers=headers)

    assert r.status_code == 401
    # The request was B's, so only B's database may have been used; A's never.
    assert registry.created == [tenant_b.database.db_name]


@integration
async def test_token_whose_user_is_not_in_the_tenant_is_401(client, make_tenant, make_user):
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    user_a = await make_user(tenant_a)

    # tid matches the host, but the user only exists in A's database.
    headers = {
        "Authorization": f"Bearer {token_for(user_a.id, tenant_b.id)}",
        "Host": tenant_b.host,
    }
    r = await client.get("/api/users/me", headers=headers)

    assert r.status_code == 401


@integration
async def test_legacy_token_without_tid_is_401(client, make_tenant, make_user):
    tenant = await make_tenant()
    user = await make_user(tenant)
    legacy = jwt.encode(
        {"user_id": str(user.id), "exp": datetime.now(UTC) + timedelta(hours=1)},
        get_settings().jwt_secret,
        algorithm=security.ALGORITHM,
    )
    r = await client.get(
        "/api/users/me", headers={"Authorization": f"Bearer {legacy}", "Host": tenant.host}
    )
    assert r.status_code == 401


@integration
async def test_x_forwarded_host_is_ignored(client, make_tenant, make_user, outbox):
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    user_a = await make_user(tenant_a)
    user_b = await make_user(tenant_b)

    # A's token on A's host, with a forwarded host pointing at B: still A.
    r = await client.get(
        "/api/users/me",
        headers={**auth_header(user_a, tenant_a), "X-Forwarded-Host": tenant_b.host},
    )
    assert r.status_code == 200
    assert r.json()["id"] == str(user_a.id)

    # B's token can't get in through A's host by claiming B in X-Forwarded-Host.
    r = await client.get(
        "/api/users/me",
        headers={
            "Authorization": auth_header(user_b, tenant_b)["Authorization"],
            "Host": tenant_a.host,
            "X-Forwarded-Host": tenant_b.host,
        },
    )
    assert r.status_code == 401

    # A magic-link request on A's host for B's user sends nothing.
    r = await client.post(
        "/api/auth/magic-link",
        headers={"Host": tenant_a.host, "X-Forwarded-Host": tenant_b.host},
        json={"email": user_b.email},
    )
    assert r.status_code == 200
    assert outbox == []


# --------------------------------------------------------------------------- magic link


@integration
async def test_magic_link_from_a_cannot_be_redeemed_on_b(
    client, make_tenant, make_user, fake_redis, outbox
):
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    user_a = await make_user(tenant_a)

    r = await client.post(
        "/api/auth/magic-link", headers={"Host": tenant_a.host}, json={"email": user_a.email}
    )
    assert r.status_code == 200
    [link] = outbox
    assert link.to == user_a.email
    assert link.base_url.split("://", 1)[1].split(":")[0] == tenant_a.host
    assert list(fake_redis.store) == [f"t:{tenant_a.id}:magic:{link.token}"]

    r = await client.get(f"/api/auth/magic-link/{link.token}", headers={"Host": tenant_b.host})
    assert r.status_code == 400

    # The failed attempt on B didn't consume it; on A it works exactly once.
    r = await client.get(f"/api/auth/magic-link/{link.token}", headers={"Host": tenant_a.host})
    assert r.status_code == 200
    access = r.json()["access_token"]
    assert jwt.decode(access, options={"verify_signature": False})["tid"] == str(tenant_a.id)

    me = await client.get(
        "/api/users/me", headers={"Authorization": f"Bearer {access}", "Host": tenant_a.host}
    )
    assert me.status_code == 200
    assert me.json()["id"] == str(user_a.id)

    r = await client.get(f"/api/auth/magic-link/{link.token}", headers={"Host": tenant_a.host})
    assert r.status_code == 400


@integration
async def test_same_email_in_two_tenants_gets_only_this_hosts_link(
    client, make_tenant, make_user, fake_redis, outbox
):
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    user_a = await make_user(tenant_a, email="shared@example.org")
    await make_user(tenant_b, email="shared@example.org")

    r = await client.post(
        "/api/auth/magic-link",
        headers={"Host": tenant_a.host},
        json={"email": "shared@example.org"},
    )

    assert r.status_code == 200
    assert len(outbox) == 1
    [(key, value)] = fake_redis.store.items()
    assert key.startswith(f"t:{tenant_a.id}:magic:")
    assert value == str(user_a.id)


# --------------------------------------------------------------------------- instance_id


@integration
async def test_create_routes_ignore_client_instance_id(client, make_tenant, make_user):
    tenant = await make_tenant()
    other = await make_tenant("Other")
    admin = await make_user(tenant, is_admin=True)
    foreign = str(other.id)
    h = auth_header(admin, tenant)
    loc = str(tenant.location.id)

    responses = [
        await client.post(
            "/api/admin/rooms",
            headers=h,
            json={"name": "Room", "location_id": loc, "instance_id": foreign},
        ),
        await client.post(
            "/api/admin/resources",
            headers=h,
            json={"name": "Res", "location_id": loc, "instance_id": foreign},
        ),
        await client.post(
            "/api/admin/locations", headers=h, json={"name": "New", "instance_id": foreign}
        ),
    ]
    for r in responses:
        assert r.status_code == 200, r.text
        assert "instance_id" not in r.json()
    r = await client.post(
        "/api/admin/resources/bulk",
        headers=h,
        json={"resources": [{"name": "Bulk", "location_id": loc, "instance_id": foreign}]},
    )
    assert r.status_code == 200
    [bulk] = r.json()
    assert "instance_id" not in bulk

    room_id, resource_id, location_id = (uuid.UUID(r.json()["id"]) for r in responses)
    # Everything landed in the host's tenant database, nothing in the one the body named.
    assert await tenant.db.get(Room, room_id) is not None
    assert await tenant.db.get(Resource, resource_id) is not None
    assert await tenant.db.get(Resource, uuid.UUID(bulk["id"])) is not None
    assert await tenant.db.get(Location, location_id) is not None
    assert await _count(other.db, Room) == 0
    assert await _count(other.db, Resource) == 0
    assert await _count(other.db, Location) == 1  # only its own HQ


async def _count(db, model) -> int:
    return len((await db.execute(select(model))).scalars().all())


async def _bookable_room(tenant) -> Room:
    """A room of `tenant` with a daily 09:00–10:00 (UTC) window."""
    room = Room(name="Room", location_id=tenant.location.id)
    tenant.db.add(room)
    await tenant.db.flush()
    tenant.db.add(
        BookableWindow(
            entity_id=room.id,
            entity_type="room",
            location_id=tenant.location.id,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )
    )
    await tenant.db.commit()
    return room


def _slot_body(room_id, location_id, **extra) -> dict:
    day = (datetime.now(UTC) + timedelta(days=7)).date()
    return {
        "entity_id": str(room_id),
        "entity_type": "room",
        "location_id": str(location_id),
        "start_time": f"{day}T09:00:00Z",
        "end_time": f"{day}T10:00:00Z",
        **extra,
    }


@integration
async def test_booking_lands_in_the_hosts_database_with_tenant_prefixed_lock(
    client, make_tenant, make_user, fake_redis
):
    tenant = await make_tenant()
    other = await make_tenant("Other")
    user = await make_user(tenant)
    room = await _bookable_room(tenant)

    r = await client.post(
        "/api/bookings",
        headers=auth_header(user, tenant),
        json=_slot_body(room.id, tenant.location.id, instance_id=str(other.id)),
    )

    assert r.status_code == 200, r.text
    assert "instance_id" not in r.json()
    assert await tenant.db.get(Booking, uuid.UUID(r.json()["id"])) is not None
    assert await _count(other.db, Booking) == 0
    assert fake_redis.lock_keys and all(
        k.startswith(f"t:{tenant.id}:lock:") for k in fake_redis.lock_keys
    )


@integration
async def test_cannot_book_another_tenants_entity(client, make_tenant, make_user, fake_redis):
    """B's rooms and locations don't exist in A's database: 404, no lock, no booking."""
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    user_a = await make_user(tenant_a)
    room_a = await _bookable_room(tenant_a)
    room_b = await _bookable_room(tenant_b)

    cases = [
        _slot_body(room_b.id, tenant_b.location.id),  # B's room at B's location
        _slot_body(room_b.id, tenant_a.location.id),  # B's room, A's location
        _slot_body(room_a.id, tenant_b.location.id),  # A's room, B's location
        {**_slot_body(room_a.id, tenant_a.location.id), "entity_type": "resource"},
    ]
    for body in cases:
        r = await client.post("/api/bookings", headers=auth_header(user_a, tenant_a), json=body)
        assert r.status_code == 404, body

    assert await _count(tenant_a.db, Booking) == 0
    assert await _count(tenant_b.db, Booking) == 0
    assert fake_redis.lock_keys == []


@integration
async def test_admin_cannot_move_booking_to_another_tenants_entity(
    client, make_tenant, make_user, fake_redis
):
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    admin_a = await make_user(tenant_a, is_admin=True)
    room_a = await _bookable_room(tenant_a)
    room_b = await _bookable_room(tenant_b)
    r = await client.post(
        "/api/bookings",
        headers=auth_header(admin_a, tenant_a),
        json=_slot_body(room_a.id, tenant_a.location.id),
    )
    assert r.status_code == 200, r.text
    booking_id = r.json()["id"]

    r = await client.patch(
        f"/api/admin/bookings/{booking_id}",
        headers=auth_header(admin_a, tenant_a),
        json={"entity_id": str(room_b.id)},
    )

    assert r.status_code == 404
    booking = await tenant_a.db.get(Booking, uuid.UUID(booking_id))
    await tenant_a.db.refresh(booking)
    assert booking.entity_id == room_a.id
    assert await _count(tenant_a.db, Booking) == 1
    assert await _count(tenant_b.db, Booking) == 0


# --------------------------------------------------------------------------- admin scope


@integration
@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("DELETE", "/api/bookings/{id}", {"reason": "x"}),
        ("PATCH", "/api/admin/bookings/{id}", {"title": "hijacked"}),
        ("PATCH", "/api/admin/bookings/{id}/acknowledge", None),
        ("PATCH", "/api/admin/bookings/{id}/flag", None),
    ],
)
async def test_admin_cannot_touch_another_tenants_booking(
    client, make_tenant, make_user, method, suffix, body
):
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    admin_a = await make_user(tenant_a, is_admin=True)
    owner_b = await make_user(tenant_b)
    start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    booking = Booking(
        location_id=tenant_b.location.id,
        entity_id=uuid.uuid4(),
        entity_type="room",
        booked_by=owner_b.id,
        start_time=start,
        end_time=start + timedelta(hours=1),
        status="confirmed",
        admin_status="pending_review",
        created_at=datetime.now(UTC),
    )
    tenant_b.db.add(booking)
    await tenant_b.db.commit()

    r = await client.request(
        method, suffix.format(id=booking.id), headers=auth_header(admin_a, tenant_a), json=body
    )

    assert r.status_code == 404
    await tenant_b.db.refresh(booking)
    assert (booking.status, booking.admin_status, booking.title) == (
        "confirmed",
        "pending_review",
        None,
    )


def test_control_plane_schema_has_no_staff_pii_columns():
    columns = {c.name for t in Tenant.metadata.sorted_tables for c in t.columns}
    assert columns == {
        "id",
        "slug",
        "name",
        "status",
        "created_at",
        "db_name",
        "db_role",
        "db_host",
        "hostname",
        "tenant_id",
    }
