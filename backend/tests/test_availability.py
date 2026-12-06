"""Unit tests for the availability colouring logic (no database needed)."""

from datetime import UTC, date, datetime, time
from types import SimpleNamespace

import pytest

from app.core.availability import _day_status, _windows_for_day

MONDAY = date(2026, 3, 2)
TUESDAY = date(2026, 3, 3)


def window(start=time(8), end=time(10), **kw):
    defaults = dict(day_of_week=None, valid_from=None, valid_until=None, blackout_dates=None)
    return SimpleNamespace(start_time=start, end_time=end, **(defaults | kw))


class TestWindowsForDay:
    def test_window_without_restrictions_applies_every_day(self):
        assert len(_windows_for_day([window()], MONDAY)) == 1

    def test_day_of_week_filter(self):
        mondays_only = window(day_of_week=[0])
        assert _windows_for_day([mondays_only], MONDAY) == [mondays_only]
        assert _windows_for_day([mondays_only], TUESDAY) == []

    def test_validity_range(self):
        w = window(valid_from=TUESDAY, valid_until=date(2026, 3, 31))
        assert _windows_for_day([w], MONDAY) == []
        assert _windows_for_day([w], TUESDAY) == [w]
        assert _windows_for_day([w], date(2026, 4, 1)) == []

    def test_blackout_date(self):
        assert _windows_for_day([window(blackout_dates=[MONDAY])], MONDAY) == []


class TestDayStatus:
    def test_no_windows_is_grey(self):
        assert _day_status([], set(), MONDAY) == "grey"

    def test_windows_without_bookings_is_green(self):
        assert _day_status([window()], set(), MONDAY) == "green"

    def test_some_slots_booked_is_yellow(self):
        windows = [window(time(8), time(10)), window(time(10), time(12))]
        booked = {(datetime(2026, 3, 2, 8), datetime(2026, 3, 2, 10))}
        assert _day_status(windows, booked, MONDAY) == "yellow"

    def test_all_slots_booked_is_red(self):
        booked = {(datetime(2026, 3, 2, 8), datetime(2026, 3, 2, 10))}
        assert _day_status([window()], booked, MONDAY) == "red"

    @pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason="BUG (roadmap P0): Postgres returns tz-aware booking times, but slots are "
        "compared as naive datetimes, so booked days never show as red/yellow.",
    )
    def test_tz_aware_bookings_from_db_are_counted(self):
        booked = {(datetime(2026, 3, 2, 8, tzinfo=UTC), datetime(2026, 3, 2, 10, tzinfo=UTC))}
        assert _day_status([window()], booked, MONDAY) == "red"
