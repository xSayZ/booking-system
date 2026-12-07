"""P0-7: httpOnly cookie sessions in Redis, CSRF header, magic-link rate limits (ADR 0003)."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import Response
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from app.core import rate_limit, sessions
from app.core.config import get_settings
from app.main import app
from app.models import User
from tests.conftest import (
    CSRF_HEADERS,
    FakeRedis,
    auth_header,
    session_cookie,
    session_for,
)

integration = pytest.mark.integration

EIGHT_HOURS = 8 * 60 * 60


def _set_env(monkeypatch, app_env: str | None) -> None:
    if app_env is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", app_env)
    get_settings.cache_clear()


def _attributes(set_cookie: str) -> tuple[str, str, set[str]]:
    """(name, value, lower-cased attributes) of one Set-Cookie header."""
    first, *rest = (part.strip() for part in set_cookie.split(";"))
    name, value = first.split("=", 1)
    return name, value, {a.lower() for a in rest}


@pytest.fixture(autouse=True)
def _production(monkeypatch) -> None:
    """Production unless a test switches to development (`_set_env`)."""
    _set_env(monkeypatch, None)


@pytest.fixture
def unit_redis(monkeypatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(sessions, "redis_client", fake)
    monkeypatch.setattr(rate_limit, "redis_client", fake)
    return fake


# --------------------------------------------------------------------------- cookie


def test_production_cookie_is_host_only_secure_httponly_lax(monkeypatch):
    _set_env(monkeypatch, None)  # APP_ENV unset = production
    response = Response()
    sessions.set_session_cookie(response, "abc")
    name, value, attrs = _attributes(response.headers["set-cookie"])
    assert (name, value) == ("__Host-session", "abc")
    assert attrs == {"httponly", "secure", "samesite=lax", "path=/", f"max-age={EIGHT_HOURS}"}
    assert not any(a.startswith("domain") for a in attrs)  # host-only: one tenant's host


def test_development_cookie_has_another_name_and_no_secure(monkeypatch):
    _set_env(monkeypatch, "development")
    response = Response()
    sessions.set_session_cookie(response, "abc")
    name, _, attrs = _attributes(response.headers["set-cookie"])
    assert name == "dev_session"  # `__Host-` requires Secure, which http:// can't set
    assert attrs == {"httponly", "samesite=lax", "path=/", f"max-age={EIGHT_HOURS}"}


@pytest.mark.parametrize("app_env", [None, "development"])
def test_clearing_the_cookie_repeats_its_attributes(monkeypatch, app_env):
    _set_env(monkeypatch, app_env)
    response = Response()
    sessions.clear_session_cookie(response)
    name, value, attrs = _attributes(response.headers["set-cookie"])
    assert name == get_settings().session_cookie_name
    assert value in ("", '""')
    assert "max-age=0" in attrs and "path=/" in attrs and "httponly" in attrs
    assert ("secure" in attrs) is (app_env is None)


# --------------------------------------------------------------------------- session store


async def test_session_is_stored_hashed_under_the_tenant_with_an_8h_ttl(unit_redis):
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    before = datetime.now(UTC)

    session_id = await sessions.create_session(tenant_id, user_id)

    assert len(session_id) >= 43  # 32 random bytes, base64url
    [key] = unit_redis.store
    assert key.startswith(f"t:{tenant_id}:session:")
    assert session_id not in key and session_id not in unit_redis.store[key]
    assert unit_redis.ttls[key] == EIGHT_HOURS
    assert await sessions.session_user_id(tenant_id, session_id) == user_id
    value = json.loads(unit_redis.store[key])
    assert value["user_id"] == str(user_id)
    created = datetime.fromisoformat(value["created_at"])
    assert created.tzinfo is not None and before <= created <= datetime.now(UTC)


async def test_session_lookup_is_bound_to_the_tenant(unit_redis):
    tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
    session_id = await sessions.create_session(tenant_a, uuid.uuid4())
    assert await sessions.session_user_id(tenant_b, session_id) is None
    assert await sessions.session_user_id(tenant_a, session_id) is not None


async def test_session_ends_8h_after_login_even_if_redis_still_has_it(unit_redis):
    tenant_id, user_id = uuid.uuid4(), uuid.uuid4()
    almost = "almost"
    expired = "expired"
    for session_id, age in (
        (almost, timedelta(hours=8) - timedelta(minutes=1)),
        (expired, timedelta(hours=8)),
    ):
        unit_redis.store[sessions.session_key(tenant_id, session_id)] = sessions.session_value(
            user_id, datetime.now(UTC) - age
        )

    assert await sessions.session_user_id(tenant_id, almost) == user_id
    assert await sessions.session_user_id(tenant_id, expired) is None
    assert sessions.session_key(tenant_id, expired) not in unit_redis.store  # cleaned up


async def test_using_a_session_does_not_extend_it(unit_redis):
    tenant_id = uuid.uuid4()
    session_id = await sessions.create_session(tenant_id, uuid.uuid4())
    writes = list(unit_redis.ttl_writes)
    for _ in range(3):
        assert await sessions.session_user_id(tenant_id, session_id)
    assert unit_redis.ttl_writes == writes


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "{}",
        '{"user_id": "x", "created_at": "2026-01-01T00:00:00+00:00"}',
        json.dumps({"user_id": str(uuid.uuid4()), "created_at": "2026-12-07T00:00:00"}),
    ],
)
async def test_malformed_session_values_are_rejected(unit_redis, raw):
    tenant_id = uuid.uuid4()
    unit_redis.store[sessions.session_key(tenant_id, "sid")] = raw
    assert await sessions.session_user_id(tenant_id, "sid") is None


# --------------------------------------------------------------------------- CSRF


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("value", [None, "", "  "])
async def test_unsafe_methods_without_the_csrf_header_are_403(method, value):
    headers = {} if value is None else {"X-Requested-With": value}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        r = await client.request(method, "/api/auth/logout", headers=headers)
    # Rejected before routing: no tenant resolution, no handler.
    assert r.status_code == 403
    assert r.json() == {"detail": "Missing X-Requested-With header"}


async def test_safe_methods_need_no_csrf_header():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        assert (await client.get("/api/health")).status_code == 200
        assert (await client.head("/api/health")).status_code in (200, 405)


@integration
async def test_csrf_header_is_required_even_with_a_valid_session(
    client, make_tenant, make_user, fake_redis
):
    tenant = await make_tenant()
    user = await make_user(tenant)
    headers = auth_header(user, tenant)
    del client.headers["X-Requested-With"]

    r = await client.post("/api/auth/logout", headers=headers)
    assert r.status_code == 403
    assert any(":session:" in k for k in fake_redis.store)  # not logged out

    r = await client.post("/api/auth/logout", headers={**headers, **CSRF_HEADERS})
    assert r.status_code == 204


# --------------------------------------------------------------------------- endpoints


async def _exchange(client, tenant, token: str, **headers: str):
    return await client.post(
        "/api/auth/magic-link/exchange",
        headers={"Host": tenant.host, **headers},
        json={"token": token},
    )


async def _log_in(client, tenant, user, outbox) -> tuple[str, str]:
    """Magic link → exchange. Returns (the exchange's Set-Cookie header, `Cookie` value)."""
    r = await client.post(
        "/api/auth/magic-link", headers={"Host": tenant.host}, json={"email": user.email}
    )
    assert r.status_code == 200
    r = await _exchange(client, tenant, outbox[-1].token)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == str(user.id)
    assert "access_token" not in r.json() and "token" not in r.text.lower()
    set_cookie = r.headers["set-cookie"]
    return set_cookie, set_cookie.split(";", 1)[0]


@integration
@pytest.mark.parametrize("app_env", [None, "development"])
async def test_magic_link_exchange_sets_the_session_cookie(
    client, make_tenant, make_user, outbox, monkeypatch, app_env
):
    _set_env(monkeypatch, app_env)
    tenant = await make_tenant()
    user = await make_user(tenant)

    set_cookie, cookie = await _log_in(client, tenant, user, outbox)

    name, _, attrs = _attributes(set_cookie)
    assert name == ("__Host-session" if app_env is None else "dev_session")
    assert {"httponly", "samesite=lax", "path=/", f"max-age={EIGHT_HOURS}"} <= attrs
    assert ("secure" in attrs) is (app_env is None)
    assert not any(a.startswith("domain") for a in attrs)
    me = await client.get("/api/users/me", headers={"Cookie": cookie, "Host": tenant.host})
    assert me.status_code == 200
    assert me.json()["id"] == str(user.id)


@integration
async def test_magic_link_exchange_is_not_a_get(client, make_tenant, make_user, fake_redis, outbox):
    """Login CSRF (P0-7 review): a top-level GET navigation carries SameSite=Lax cookies and
    skips the CSRF check, so a GET must never redeem a token or set a session cookie."""
    tenant = await make_tenant()
    user = await make_user(tenant)
    r = await client.post(
        "/api/auth/magic-link", headers={"Host": tenant.host}, json={"email": user.email}
    )
    token = outbox[-1].token

    old_path = f"/api/auth/magic-link/{token}"
    for path in (old_path, f"/api/auth/magic-link/exchange?token={token}"):
        r = await client.get(path, headers={"Host": tenant.host})
        assert r.status_code in (404, 405), (path, r.status_code)
        assert "set-cookie" not in r.headers
    assert not any(":session:" in k for k in fake_redis.store)
    assert any(k.endswith(f":magic:{token}") for k in fake_redis.store)  # not consumed

    # The real exchange still works afterwards.
    r = await _exchange(client, tenant, token)
    assert r.status_code == 200 and "set-cookie" in r.headers


@integration
async def test_magic_link_exchange_requires_the_csrf_header(
    client, make_tenant, make_user, fake_redis, outbox
):
    tenant = await make_tenant()
    user = await make_user(tenant)
    await client.post(
        "/api/auth/magic-link", headers={"Host": tenant.host}, json={"email": user.email}
    )
    token = outbox[-1].token
    del client.headers["X-Requested-With"]

    r = await _exchange(client, tenant, token)

    assert r.status_code == 403
    assert "set-cookie" not in r.headers
    assert not any(":session:" in k for k in fake_redis.store)
    assert any(k.endswith(f":magic:{token}") for k in fake_redis.store)  # not consumed
    r = await _exchange(client, tenant, token, **CSRF_HEADERS)
    assert r.status_code == 200


@integration
async def test_production_ignores_the_development_cookie_name(client, make_tenant, make_user):
    tenant = await make_tenant()
    user = await make_user(tenant)
    session_id = session_for(user.id, tenant.id)
    r = await client.get(
        "/api/users/me", headers={"Cookie": f"dev_session={session_id}", "Host": tenant.host}
    )
    assert r.status_code == 401


@integration
async def test_logout_revokes_the_session_and_clears_the_cookie(
    client, make_tenant, make_user, fake_redis, outbox
):
    tenant = await make_tenant()
    user = await make_user(tenant)
    _, cookie = await _log_in(client, tenant, user, outbox)
    headers = {"Cookie": cookie, "Host": tenant.host}
    assert (await client.get("/api/users/me", headers=headers)).status_code == 200

    r = await client.post("/api/auth/logout", headers=headers)

    assert r.status_code == 204
    name, _, attrs = _attributes(r.headers["set-cookie"])
    assert name == "__Host-session" and "max-age=0" in attrs
    assert not any(":session:" in k for k in fake_redis.store)
    # A copy of the cookie (e.g. stolen before logout) is dead too.
    assert (await client.get("/api/users/me", headers=headers)).status_code == 401
    assert (await client.post("/api/auth/logout", headers=headers)).status_code == 401


@integration
async def test_logging_in_again_replaces_the_browsers_old_session(
    client, make_tenant, make_user, fake_redis, outbox
):
    tenant = await make_tenant()
    user = await make_user(tenant)
    _, old_cookie = await _log_in(client, tenant, user, outbox)
    r = await client.post(
        "/api/auth/magic-link", headers={"Host": tenant.host}, json={"email": user.email}
    )
    r = await _exchange(client, tenant, outbox[-1].token, Cookie=old_cookie)
    assert r.status_code == 200
    assert len([k for k in fake_redis.store if ":session:" in k]) == 1
    old = await client.get("/api/users/me", headers={"Cookie": old_cookie, "Host": tenant.host})
    assert old.status_code == 401


@integration
async def test_session_expires_8h_after_login(client, make_tenant, make_user, fake_redis):
    tenant = await make_tenant()
    user = await make_user(tenant)

    fresh = session_for(user.id, tenant.id, age=timedelta(hours=7, minutes=59))
    r = await client.get(
        "/api/users/me", headers={"Cookie": session_cookie(fresh), "Host": tenant.host}
    )
    assert r.status_code == 200
    assert fake_redis.ttl_writes == []  # using it didn't slide the TTL

    stale = session_for(user.id, tenant.id, age=timedelta(hours=8))
    r = await client.get(
        "/api/users/me", headers={"Cookie": session_cookie(stale), "Host": tenant.host}
    )
    assert r.status_code == 401
    # The browser is told to drop the dead cookie.
    name, _, attrs = _attributes(r.headers["set-cookie"])
    assert name == "__Host-session" and "max-age=0" in attrs


@integration
async def test_session_of_tenant_a_is_rejected_on_tenant_b(
    client, make_tenant, make_user, registry
):
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    user_a = await make_user(tenant_a)
    # Same user ID in B's database: only the key prefix keeps the session out.
    tenant_b.db.add(User(id=user_a.id, email="same-id@example.org", name="B"))
    await tenant_b.db.commit()
    cookie = auth_header(user_a, tenant_a)["Cookie"]

    r = await client.get("/api/users/me", headers={"Cookie": cookie, "Host": tenant_b.host})
    assert r.status_code == 401
    r = await client.get("/api/users/me", headers={"Cookie": cookie, "Host": tenant_a.host})
    assert r.status_code == 200


@integration
async def test_bearer_header_is_no_longer_accepted(client, make_tenant, make_user):
    tenant = await make_tenant()
    user = await make_user(tenant)
    session_id = session_for(user.id, tenant.id)  # a live session, sent the old way

    for value in (f"Bearer {session_id}", "Bearer eyJhbGciOiJIUzI1NiJ9.e30.x"):
        r = await client.get("/api/users/me", headers={"Authorization": value, "Host": tenant.host})
        assert r.status_code == 401
        assert "set-cookie" not in r.headers


# --------------------------------------------------------------------------- rate limits


def _request(client_host: str | None, forwarded: list[str] | None = None) -> Request:
    headers = [(b"x-forwarded-for", v.encode()) for v in forwarded or []]
    scope = {"type": "http", "method": "POST", "path": "/", "headers": headers}
    if client_host:
        scope["client"] = (client_host, 1234)
    return Request(scope)


def test_client_ip_ignores_x_forwarded_for_by_default(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    assert rate_limit.client_ip(_request("10.0.0.9", ["1.2.3.4"])) == "10.0.0.9"
    assert rate_limit.client_ip(_request(None)) == "unknown"


def test_client_ip_trusts_only_the_configured_proxy_hops(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    get_settings.cache_clear()
    # The client prepends a fake address; our proxy appends the one it saw.
    assert rate_limit.client_ip(_request("10.0.0.9", ["6.6.6.6, 1.2.3.4"])) == "1.2.3.4"
    assert rate_limit.client_ip(_request("10.0.0.9", ["6.6.6.6", "1.2.3.4"])) == "1.2.3.4"
    assert rate_limit.client_ip(_request("10.0.0.9")) == "10.0.0.9"  # not via the proxy
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "2")
    get_settings.cache_clear()
    assert rate_limit.client_ip(_request("10.0.0.9", ["6.6.6.6, 1.2.3.4, 10.0.0.2"])) == ("1.2.3.4")


async def _ask(client, tenant, email: str, forwarded_for: str | None = None):
    headers = {"Host": tenant.host}
    if forwarded_for:
        headers["X-Forwarded-For"] = forwarded_for
    return await client.post("/api/auth/magic-link", headers=headers, json={"email": email})


def _assert_no_personal_data_in_keys(fake_redis, *values: str) -> None:
    for key in fake_redis.store:
        for value in values:
            assert value.lower() not in key.lower(), key


@integration
async def test_magic_link_is_rate_limited_per_email(
    client, make_tenant, make_user, fake_redis, outbox
):
    tenant = await make_tenant("A")
    other = await make_tenant("B")
    known = await make_user(tenant, email="Known.Person@example.org")
    unknown = "nobody@example.org"

    for email in (known.email, unknown):
        responses = [await _ask(client, tenant, email) for _ in range(5)]
        assert {(r.status_code, r.text) for r in responses} == {
            (200, '{"message":"If that email exists, a link has been sent"}')
        }
        r = await _ask(client, tenant, email)
        assert r.status_code == 429
        assert r.json() == {"detail": "Too many requests"}
        assert r.headers["retry-after"] == "900"
    assert len(outbox) == 5  # the 6th request for the known address sent nothing
    # Case doesn't open a new window.
    assert (await _ask(client, tenant, known.email.upper())).status_code == 429

    # Another tenant's counters are its own.
    assert (await _ask(client, other, unknown)).status_code == 200

    keys = [k for k in fake_redis.store if ":ratelimit:" in k]
    assert keys and all(k.startswith((f"t:{tenant.id}:", f"t:{other.id}:")) for k in keys)
    assert all(fake_redis.ttls[k] == 900 for k in keys)
    _assert_no_personal_data_in_keys(fake_redis, known.email, "known.person", unknown, "nobody")


@integration
async def test_magic_link_is_rate_limited_per_ip(client, make_tenant, fake_redis, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    monkeypatch.setenv("MAGIC_LINK_RATE_PER_IP", "4")  # explicit: the default is much higher
    get_settings.cache_clear()
    tenant = await make_tenant()

    for i in range(4):
        r = await _ask(client, tenant, f"user{i}@example.org", forwarded_for="203.0.113.7")
        assert r.status_code == 200
    r = await _ask(client, tenant, "user4@example.org", forwarded_for="203.0.113.7")
    assert r.status_code == 429
    assert r.headers["retry-after"] == "900"
    # A different client IP (as our proxy reports it) is not affected.
    r = await _ask(client, tenant, "user5@example.org", forwarded_for="203.0.113.8")
    assert r.status_code == 200

    ip_keys = [k for k in fake_redis.store if ":ratelimit:magic-link:ip:" in k]
    assert len(ip_keys) == 2 and all(k.startswith(f"t:{tenant.id}:") for k in ip_keys)
    _assert_no_personal_data_in_keys(fake_redis, "203.0.113.7", "203.0.113.8", "example.org")


@integration
async def test_rate_limits_are_configurable(client, make_tenant, monkeypatch):
    monkeypatch.setenv("MAGIC_LINK_RATE_PER_EMAIL", "1")
    monkeypatch.setenv("MAGIC_LINK_RATE_WINDOW_SECONDS", "60")
    get_settings.cache_clear()
    tenant = await make_tenant()
    assert (await _ask(client, tenant, "a@example.org")).status_code == 200
    r = await _ask(client, tenant, "a@example.org")
    assert r.status_code == 429
    assert r.headers["retry-after"] == "60"


@integration
async def test_spoofed_x_forwarded_for_does_not_escape_the_ip_limit(
    client, make_tenant, monkeypatch
):
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)  # default: no proxy trusted
    monkeypatch.setenv("MAGIC_LINK_RATE_PER_IP", "3")
    get_settings.cache_clear()
    tenant = await make_tenant()
    for i in range(3):
        r = await _ask(client, tenant, f"u{i}@example.org", forwarded_for=f"198.51.100.{i}")
        assert r.status_code == 200
    r = await _ask(client, tenant, "u9@example.org", forwarded_for="198.51.100.99")
    assert r.status_code == 429
