"""Unit tests for availability colouring and slot matching (no database needed)."""

from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from app.core.availability import _day_status, bookable_slot, windows_for_day
from app.core.booking_engine import lock_key, match_window
from app.core.timezones import as_utc, local_days_utc, local_to_utc, slot_utc

MONDAY = date(2026, 3, 2)
TUESDAY = date(2026, 3, 3)


def window(start=time(8), end=time(10), **kw):
    defaults = dict(day_of_week=None, valid_from=None, valid_until=None, blackout_dates=None)
    return SimpleNamespace(start_time=start, end_time=end, **(defaults | kw))


class TestWindowsForDay:
    def test_window_without_restrictions_applies_every_day(self):
        assert len(windows_for_day([window()], MONDAY)) == 1

    def test_day_of_week_filter(self):
        mondays_only = window(day_of_week=[0])
        assert windows_for_day([mondays_only], MONDAY) == [mondays_only]
        assert windows_for_day([mondays_only], TUESDAY) == []

    def test_validity_range(self):
        w = window(valid_from=TUESDAY, valid_until=date(2026, 3, 31))
        assert windows_for_day([w], MONDAY) == []
        assert windows_for_day([w], TUESDAY) == [w]
        assert windows_for_day([w], date(2026, 4, 1)) == []

    def test_blackout_date(self):
        assert windows_for_day([window(blackout_dates=[MONDAY])], MONDAY) == []


class TestDayStatus:
    def test_no_windows_is_grey(self):
        assert _day_status([], set(), MONDAY) == "grey"

    def test_windows_without_bookings_is_green(self):
        assert _day_status([window()], set(), MONDAY) == "green"

    def test_some_slots_booked_is_yellow(self):
        windows = [window(time(8), time(10)), window(time(10), time(12))]
        booked = {(datetime(2026, 3, 2, 8, tzinfo=UTC), datetime(2026, 3, 2, 10, tzinfo=UTC))}
        assert _day_status(windows, booked, MONDAY) == "yellow"

    def test_all_slots_booked_is_red(self):
        booked = {(datetime(2026, 3, 2, 8, tzinfo=UTC), datetime(2026, 3, 2, 10, tzinfo=UTC))}
        assert _day_status([window()], booked, MONDAY) == "red"

    def test_tz_aware_bookings_from_db_are_counted(self):
        booked = {(datetime(2026, 3, 2, 8, tzinfo=UTC), datetime(2026, 3, 2, 10, tzinfo=UTC))}
        assert _day_status([window()], booked, MONDAY) == "red"


# --------------------------------------------------------------------------- P0-5: timezones
STOCKHOLM = ZoneInfo("Europe/Stockholm")
# 2026 DST changes in Europe/Stockholm: Sunday 29 March (CET +01 → CEST +02) and
# Sunday 25 October (CEST +02 → CET +01), both at 01:00 UTC.
SPRING = date(2026, 3, 29)
AUTUMN = date(2026, 10, 25)


def _utc(*args) -> datetime:
    return datetime(*args, tzinfo=UTC)


def _hour(slot: tuple[datetime, datetime], hours: int) -> tuple[datetime, datetime]:
    return slot[0] + timedelta(hours=hours), slot[1] + timedelta(hours=hours)


# A 08:00–09:00 local window, on each side of both DST changes, and the UTC slot it means.
DST_CASES = [
    pytest.param(
        SPRING - timedelta(days=1),
        (_utc(2026, 3, 28, 7), _utc(2026, 3, 28, 8)),
        id="sat-before-spring-CET",
    ),
    pytest.param(SPRING, (_utc(2026, 3, 29, 6), _utc(2026, 3, 29, 7)), id="spring-sunday-CEST"),
    pytest.param(
        AUTUMN - timedelta(days=1),
        (_utc(2026, 10, 24, 6), _utc(2026, 10, 24, 7)),
        id="sat-before-autumn-CEST",
    ),
    pytest.param(AUTUMN, (_utc(2026, 10, 25, 7), _utc(2026, 10, 25, 8)), id="autumn-sunday-CET"),
]


def test_dst_dates_are_the_transition_sundays():
    for day in (SPRING, AUTUMN):
        before = datetime.combine(day - timedelta(days=1), time(12), tzinfo=STOCKHOLM)
        after = datetime.combine(day, time(12), tzinfo=STOCKHOLM)
        assert day.weekday() == 6 and before.utcoffset() != after.utcoffset()


class TestDstBoundary:
    @pytest.mark.parametrize(("day", "utc_slot"), DST_CASES)
    def test_local_window_maps_to_the_days_utc_offset(self, day, utc_slot):
        assert slot_utc(day, time(8), time(9), STOCKHOLM) == utc_slot

    @pytest.mark.parametrize(("day", "utc_slot"), DST_CASES)
    def test_booking_stored_in_utc_colours_its_local_day(self, day, utc_slot):
        w = window(time(8), time(9))
        assert _day_status([w], {utc_slot}, day, STOCKHOLM) == "red"
        # The same wall-clock hour at the other side's offset is a different slot.
        for wrong in (_hour(utc_slot, -1), _hour(utc_slot, 1)):
            assert _day_status([w], {wrong}, day, STOCKHOLM) == "green"

    @pytest.mark.parametrize(("day", "utc_slot"), DST_CASES)
    def test_booking_engine_matches_the_same_slot(self, day, utc_slot):
        w = window(time(8), time(9))
        assert match_window([w], *utc_slot, STOCKHOLM) is w
        # The same instant written with a local offset is the same slot.
        local = tuple(t.astimezone(STOCKHOLM) for t in utc_slot)
        assert match_window([w], *local, STOCKHOLM) is w
        for wrong in (_hour(utc_slot, -1), _hour(utc_slot, 1)):
            assert match_window([w], *wrong, STOCKHOLM) is None

    @pytest.mark.parametrize(
        ("day", "utc_slot"),
        [
            # 01:00 CET → 04:00 CEST is two hours long.
            (SPRING, (_utc(2026, 3, 29, 0), _utc(2026, 3, 29, 2))),
            # 01:00 CEST → 04:00 CET is four hours, and starts on the previous UTC day.
            (AUTUMN, (_utc(2026, 10, 24, 23), _utc(2026, 10, 25, 3))),
        ],
    )
    def test_window_spanning_the_change(self, day, utc_slot):
        w = window(time(1), time(4))
        assert slot_utc(day, time(1), time(4), STOCKHOLM) == utc_slot
        assert match_window([w], *utc_slot, STOCKHOLM) is w
        assert _day_status([w], {utc_slot}, day, STOCKHOLM) == "red"
        # It's on its local day's range, which is what availability fetches bookings by.
        range_start, range_end = local_days_utc(day, day, STOCKHOLM)
        assert range_start <= utc_slot[0] < range_end

    def test_window_rules_use_the_local_day(self):
        """23:30 UTC Sunday 29 March is 01:30 Monday in Stockholm: Monday's window applies."""
        mondays = window(time(1, 30), time(2, 30), day_of_week=[0])
        start, end = _utc(2026, 3, 29, 23, 30), _utc(2026, 3, 30, 0, 30)
        assert match_window([mondays], start, end, STOCKHOLM) is mondays
        assert _day_status([mondays], {(start, end)}, date(2026, 3, 30), STOCKHOLM) == "red"


def test_month_range_is_local_midnight_to_local_midnight_in_utc():
    assert local_days_utc(date(2026, 3, 1), date(2026, 3, 31), STOCKHOLM) == (
        _utc(2026, 2, 28, 23),  # 1 March 00:00 CET
        _utc(2026, 3, 31, 22),  # 1 April 00:00 CEST
    )


def test_naive_datetimes_are_refused_not_guessed():
    naive = datetime(2026, 3, 2, 8)
    with pytest.raises(ValueError):
        as_utc(naive)
    with pytest.raises(ValueError):
        match_window([window()], naive, naive + timedelta(hours=2), UTC)


def test_lock_key_is_the_same_for_one_instant_in_any_offset():
    tenant, entity = uuid4(), uuid4()
    start, end = _utc(2026, 3, 29, 6), _utc(2026, 3, 29, 7)
    local = lock_key(tenant, entity, start.astimezone(STOCKHOLM), end.astimezone(STOCKHOLM))
    assert local == lock_key(tenant, entity, start, end)
    assert local.endswith(":2026-03-29T06:00:00+00:00:2026-03-29T07:00:00+00:00")


class TestEmptyOrInvertedSlots:
    """Windows whose slot is empty or inverted on a day must never be bookable or counted:
    the overlap check (start < end AND end > start) can't see such a range, so N people
    could book it. Stockholm skips 02:00–03:00 local on 29 March 2026."""

    @pytest.mark.parametrize(
        ("start", "end", "utc_slot"),
        [
            # 02:00 doesn't exist (fold=0 → +01 → 01:00Z); 03:00 CEST is 01:00Z: empty.
            (time(2), time(3), (_utc(2026, 3, 29, 1), _utc(2026, 3, 29, 1))),
            # Both ends in the gap: both clip to the transition instant, 01:00Z: empty.
            (time(2, 15), time(2, 45), (_utc(2026, 3, 29, 1), _utc(2026, 3, 29, 1))),
        ],
        ids=["02:00-03:00", "02:15-02:45"],
    )
    def test_window_in_the_spring_gap_is_not_bookable_or_counted(self, start, end, utc_slot):
        gap = window(start, end)
        assert slot_utc(SPRING, start, end, STOCKHOLM) == utc_slot
        assert bookable_slot(SPRING, gap, STOCKHOLM) is None
        assert match_window([gap], *utc_slot, STOCKHOLM) is None
        # Alone it leaves no bookable slot that day, booked "slot" or not.
        assert _day_status([gap], {utc_slot}, SPRING, STOCKHOLM) == "grey"
        # Next to a real window it's not part of the total: booking 08:00 fills the day.
        real = window(time(8), time(9))
        eight = (_utc(2026, 3, 29, 6), _utc(2026, 3, 29, 7))
        assert _day_status([gap, real], {utc_slot, eight}, SPRING, STOCKHOLM) == "red"
        assert _day_status([gap, real], {utc_slot}, SPRING, STOCKHOLM) == "green"
        # The same window on an ordinary day is a normal one-hour (or 30-minute) slot.
        assert bookable_slot(SPRING - timedelta(days=1), gap, STOCKHOLM) is not None

    @pytest.mark.parametrize(
        ("start", "end", "utc_slot"),
        [
            # 02:30 doesn't exist: clipped to 03:00 CEST (01:00Z), not shifted to 03:30.
            (time(2, 30), time(4), (_utc(2026, 3, 29, 1), _utc(2026, 3, 29, 2))),
            (time(2, 30), time(3, 15), (_utc(2026, 3, 29, 1), _utc(2026, 3, 29, 1, 15))),
            # 02:30 as an end: clipped to 02:00 CET (also 01:00Z), not stretched to 03:30.
            (time(1, 30), time(2, 30), (_utc(2026, 3, 29, 0, 30), _utc(2026, 3, 29, 1))),
        ],
        ids=["02:30-04:00", "02:30-03:15", "01:30-02:30"],
    )
    def test_window_partly_in_the_spring_gap_is_clipped(self, start, end, utc_slot):
        partial = window(start, end)
        assert bookable_slot(SPRING, partial, STOCKHOLM) == utc_slot
        assert match_window([partial], *utc_slot, STOCKHOLM) is partial
        assert _day_status([partial], {utc_slot}, SPRING, STOCKHOLM) == "red"
        # The old fold=0 reading (the gap time at the pre-change offset) is not the slot.
        unclipped = tuple(
            datetime.combine(SPRING, t, tzinfo=STOCKHOLM).astimezone(UTC) for t in (start, end)
        )
        assert unclipped != utc_slot
        assert match_window([partial], *unclipped, STOCKHOLM) is None

    def test_clipping_is_the_transition_instant_in_other_zones(self):
        # New York springs forward at 02:00 EST (07:00Z) on 14 March 2027; Lord Howe by 30
        # minutes at 02:00 local (15:30Z the day before) on 3 October 2027.
        new_york = ZoneInfo("America/New_York")
        assert local_to_utc(date(2027, 3, 14), time(2, 30), new_york) == _utc(2027, 3, 14, 7)
        lord_howe = ZoneInfo("Australia/Lord_Howe")
        assert local_to_utc(date(2027, 10, 3), time(2, 15), lord_howe) == _utc(2027, 10, 2, 15, 30)
        # An existing time is unaffected, a repeated one still takes its first occurrence.
        assert local_to_utc(AUTUMN, time(2, 30), STOCKHOLM) == _utc(2026, 10, 25, 0, 30)
        assert local_to_utc(SPRING, time(3), STOCKHOLM) == _utc(2026, 3, 29, 1)

    def test_overnight_window_is_not_bookable(self):
        overnight = window(time(22), time(6))
        assert bookable_slot(MONDAY, overnight, UTC) is None
        assert _day_status([overnight], set(), MONDAY) == "grey"
        assert match_window([overnight], _utc(2026, 3, 2, 22), _utc(2026, 3, 3, 6), UTC) is None

    def test_empty_or_inverted_booking_never_matches(self):
        w = window(time(8), time(10))
        assert match_window([w], _utc(2026, 3, 2, 8), _utc(2026, 3, 2, 8), UTC) is None
        assert match_window([w], _utc(2026, 3, 2, 10), _utc(2026, 3, 2, 8), UTC) is None
