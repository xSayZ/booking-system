"""P0-5: booking and availability colouring agree on slots in the location's timezone,
across DST changes, through the real API and a real tenant database."""

import logging
from datetime import date, time

import pytest

from app.models import BookableWindow, InstanceConfig, Room
from tests.conftest import auth_header

integration = pytest.mark.integration

# 2027 DST changes in Europe/Stockholm: Sunday 28 March (+01 → +02), Sunday 31 October
# (+02 → +01). A daily 08:00–09:00 local window is the first UTC slot on each day; the
# second is 08:00 local at the other side's offset, i.e. 07:00 or 09:00 local: no window.
SLOTS = {
    "2027-03-27": (("2027-03-27T07:00:00Z", "2027-03-27T08:00:00Z"), "T06:00:00Z"),  # CET
    "2027-03-28": (("2027-03-28T06:00:00Z", "2027-03-28T07:00:00Z"), "T07:00:00Z"),  # CEST
    "2027-10-30": (("2027-10-30T06:00:00Z", "2027-10-30T07:00:00Z"), "T07:00:00Z"),  # CEST
    "2027-10-31": (("2027-10-31T07:00:00Z", "2027-10-31T08:00:00Z"), "T06:00:00Z"),  # CET
}


def _wrong(day: str, wrong_start: str) -> tuple[str, str]:
    start_hour = int(wrong_start[1:3])
    return f"{day}{wrong_start}", f"{day}T{start_hour + 1:02d}:00:00Z"


async def _stockholm_room(tenant) -> Room:
    tenant.location.timezone = "Europe/Stockholm"
    room = Room(name="Room", location_id=tenant.location.id)
    tenant.db.add(room)
    await tenant.db.flush()
    tenant.db.add(
        BookableWindow(
            entity_id=room.id,
            entity_type="room",
            location_id=tenant.location.id,
            start_time=time(8, 0),
            end_time=time(9, 0),
        )
    )
    await tenant.db.commit()
    return room


def _body(room, tenant, start: str, end: str) -> dict:
    return {
        "entity_id": str(room.id),
        "entity_type": "room",
        "location_id": str(tenant.location.id),
        "start_time": start,
        "end_time": end,
    }


async def _calendar(client, h, room, year: int, month: int) -> dict[str, str]:
    r = await client.get(
        "/api/availability/calendar",
        headers=h,
        params={"entity_id": str(room.id), "entity_type": "room", "year": year, "month": month},
    )
    assert r.status_code == 200, r.text
    return r.json()


@integration
async def test_dst_bookings_are_accepted_and_coloured_on_their_local_day(
    client, make_tenant, make_user, fake_redis
):
    for day in ("2027-03-28", "2027-10-31"):
        assert date.fromisoformat(day).weekday() == 6
    tenant = await make_tenant()
    user = await make_user(tenant)
    room = await _stockholm_room(tenant)
    h = auth_header(user, tenant)

    for day, ((start, end), wrong_start) in SLOTS.items():
        r = await client.post(
            "/api/bookings", headers=h, json=_body(room, tenant, *_wrong(day, wrong_start))
        )
        assert r.status_code == 400, (day, r.text)

        r = await client.post("/api/bookings", headers=h, json=_body(room, tenant, start, end))
        assert r.status_code == 200, (day, r.text)
        assert r.json()["start_time"].startswith(start.removesuffix("Z")), r.json()

    march = await _calendar(client, h, room, 2027, 3)
    october = await _calendar(client, h, room, 2027, 10)
    for day in SLOTS:
        assert (march | october)[day] == "red", day
    assert march["2027-03-26"] == october["2027-10-29"] == "green"


@integration
async def test_offsets_are_normalised_and_naive_times_refused(
    client, make_tenant, make_user, fake_redis
):
    tenant = await make_tenant()
    admin = await make_user(tenant, is_admin=True)
    room = await _stockholm_room(tenant)
    h = auth_header(admin, tenant)

    # Naive: which 08:00? Refused rather than guessed.
    r = await client.post(
        "/api/bookings",
        headers=h,
        json=_body(room, tenant, "2027-10-30T08:00:00", "2027-10-30T09:00:00"),
    )
    assert r.status_code == 422, r.text

    # The local offset form of the CEST slot is the same booking, stored and locked in UTC.
    r = await client.post(
        "/api/bookings",
        headers=h,
        json=_body(room, tenant, "2027-10-30T08:00:00+02:00", "2027-10-30T09:00:00+02:00"),
    )
    assert r.status_code == 200, r.text
    booking_id = r.json()["id"]
    assert fake_redis.lock_keys[-1].endswith(":2027-10-30T06:00:00+00:00:2027-10-30T07:00:00+00:00")
    r = await client.post(
        "/api/bookings", headers=h, json=_body(room, tenant, *SLOTS["2027-10-30"][0])
    )
    assert r.status_code == 409, r.text

    # Admin move across the DST change: 08:00 local the next day is an hour later in UTC.
    r = await client.patch(
        f"/api/admin/bookings/{booking_id}",
        headers=h,
        json={"start_time": "2027-10-31T07:00:00Z", "end_time": "2027-10-31T08:00:00Z"},
    )
    assert r.status_code == 200, r.text
    r = await client.patch(
        f"/api/admin/bookings/{booking_id}",
        headers=h,
        json={"start_time": "2027-10-31T06:00:00Z", "end_time": "2027-10-31T07:00:00Z"},
    )
    assert r.status_code == 400, r.text
    october = await _calendar(client, h, room, 2027, 10)
    assert october["2027-10-30"] == "green" and october["2027-10-31"] == "red"


# --------------------------------------------------------------------------- end > start


@integration
async def test_bookings_must_end_after_they_start(client, make_tenant, make_user, fake_redis):
    tenant = await make_tenant()
    admin = await make_user(tenant, is_admin=True)
    room = await _stockholm_room(tenant)
    h = auth_header(admin, tenant)
    start, end = SLOTS["2027-10-30"][0]

    for bad_start, bad_end in ((start, start), (end, start)):
        r = await client.post(
            "/api/bookings", headers=h, json=_body(room, tenant, bad_start, bad_end)
        )
        assert r.status_code == 422, r.text
    assert fake_redis.lock_keys == []

    r = await client.post("/api/bookings", headers=h, json=_body(room, tenant, start, end))
    assert r.status_code == 200, r.text
    path = f"/api/admin/bookings/{r.json()['id']}"

    # Both bounds in the request: the schema refuses it.
    r = await client.patch(path, headers=h, json={"start_time": end, "end_time": start})
    assert r.status_code == 422, r.text
    # One bound, inverted only once merged with the stored other bound: the engine refuses it.
    r = await client.patch(path, headers=h, json={"end_time": "2027-10-30T05:00:00Z"})
    assert r.status_code == 422, r.text
    r = await client.patch(path, headers=h, json={"start_time": end})
    assert r.status_code == 422, r.text


@integration
async def test_windows_must_be_same_day_wall_clock_times(client, make_tenant, make_user):
    tenant = await make_tenant()
    admin = await make_user(tenant, is_admin=True)
    room = await _stockholm_room(tenant)
    h = auth_header(admin, tenant)

    def body(start: str, end: str) -> dict:
        return {
            "entity_id": str(room.id),
            "entity_type": "room",
            "location_id": str(tenant.location.id),
            "start_time": start,
            "end_time": end,
        }

    for start, end in (
        ("10:00", "10:00"),  # empty
        ("10:00", "09:00"),  # inverted
        ("22:00", "06:00"),  # overnight: not supported
        ("08:00+01:00", "09:00+01:00"),  # an offset: windows are location-local
    ):
        r = await client.post("/api/admin/windows", headers=h, json=body(start, end))
        assert r.status_code == 422, (start, end, r.text)

    r = await client.post("/api/admin/windows", headers=h, json=body("10:00", "11:00"))
    assert r.status_code == 200, r.text


# --------------------------------------------------------------------------- tz fallback
# 08:00 local on Friday 15 January 2027: Helsinki (+02) is 06:00Z, Stockholm (+01) 07:00Z.
HELSINKI_EIGHT = ("2027-01-15T06:00:00Z", "2027-01-15T07:00:00Z")
STOCKHOLM_EIGHT = ("2027-01-15T07:00:00Z", "2027-01-15T08:00:00Z")


async def _room_with_location_tz(tenant, location_tz: str | None, tenant_tz: str | None) -> Room:
    room = await _stockholm_room(tenant)
    tenant.location.timezone = location_tz
    if tenant_tz is not None:
        tenant.db.add(InstanceConfig(id=1, name="Test tenant", timezone=tenant_tz))
    await tenant.db.commit()
    return room


async def _accepts(client, h, room, tenant, accepted, rejected) -> None:
    r = await client.post("/api/bookings", headers=h, json=_body(room, tenant, *rejected))
    assert r.status_code == 400, r.text
    r = await client.post("/api/bookings", headers=h, json=_body(room, tenant, *accepted))
    assert r.status_code == 200, r.text


@integration
async def test_location_without_timezone_uses_the_tenants(
    client, make_tenant, make_user, fake_redis
):
    tenant = await make_tenant()
    user = await make_user(tenant)
    room = await _room_with_location_tz(tenant, None, "Europe/Helsinki")
    await _accepts(client, auth_header(user, tenant), room, tenant, HELSINKI_EIGHT, STOCKHOLM_EIGHT)


@integration
async def test_no_timezone_anywhere_defaults_to_stockholm(
    client, make_tenant, make_user, fake_redis
):
    tenant = await make_tenant()
    user = await make_user(tenant)
    room = await _room_with_location_tz(tenant, None, None)
    await _accepts(client, auth_header(user, tenant), room, tenant, STOCKHOLM_EIGHT, HELSINKI_EIGHT)


@integration
async def test_unknown_stored_timezone_falls_back_and_logs_only_ids(
    client, make_tenant, make_user, fake_redis, caplog
):
    tenant = await make_tenant()
    user = await make_user(tenant, email="person.name@example.org")
    # Written straight to the DB: the API validator would refuse it.
    room = await _room_with_location_tz(tenant, "Not/AZone", "Europe/Helsinki")

    with caplog.at_level(logging.WARNING, logger="app.core.timezones"):
        await _accepts(
            client, auth_header(user, tenant), room, tenant, HELSINKI_EIGHT, STOCKHOLM_EIGHT
        )

    messages = [r.getMessage() for r in caplog.records if r.name == "app.core.timezones"]
    assert messages and set(messages) == {f"unknown timezone on the location of room {room.id}"}
    for text in messages:
        assert "Not/AZone" not in text and tenant.location.name not in text
        assert "person.name" not in text
