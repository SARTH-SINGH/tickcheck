"""`out_of_session`, on both engines and on real dates."""

from datetime import UTC, datetime
from typing import Any

import polars as pl
import pytest
from conftest import Finder

from tickcheck.checks import get_check
from tickcheck.model import ConfigError


def at(text: str) -> int:
    """ISO time in UTC to nanoseconds."""
    return int(datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp()) * 10**9


def outside(find: Finder, times: list[int | None], sessions: Any, **params: bool) -> list[int]:
    """The places in `times` that are outside."""
    data = pl.DataFrame(
        {"ts": times, "symbol": ["A"] * len(times), "price": 1.0, "size": 1.0},
        schema={"ts": pl.Int64, "symbol": pl.String, "price": pl.Float64, "size": pl.Float64},
    )
    return [v["row"] for v in find("out_of_session", data, sessions=sessions, **params)]


def edges(opened: str, closed: str) -> list[int | None]:
    """Just before and at the open, just before, at and after the close."""
    return [at(opened) - 1, at(opened), at(closed) - 1, at(closed), at(closed) + 1]


# The same local hours are another UTC time after the clocks change.
CLOCK_CHANGES = [
    ("XNYS", ("2026-03-06T14:30", "2026-03-06T21:00"), ("2026-03-09T13:30", "2026-03-09T20:00")),
    ("XNYS", ("2026-10-30T13:30", "2026-10-30T20:00"), ("2026-11-02T14:30", "2026-11-02T21:00")),
    ("XLON", ("2026-03-27T08:00", "2026-03-27T16:30"), ("2026-03-30T07:00", "2026-03-30T15:30")),
    ("XLON", ("2026-10-23T07:00", "2026-10-23T15:30"), ("2026-10-26T08:00", "2026-10-26T16:30")),
]


@pytest.mark.parametrize(("calendar", "friday", "monday"), CLOCK_CHANGES)
def test_dst_transition_day_session_bounds(
    find: Finder, calendar: str, friday: tuple[str, str], monday: tuple[str, str]
) -> None:
    for day in (friday, monday):
        assert outside(find, edges(*day), calendar) == [0, 3, 4]
        assert outside(find, edges(*day), calendar, include_close=True) == [0, 4]


def test_a_session_on_the_day_the_clocks_change(find: Finder) -> None:
    """Sunday 8 March 2026 in New York. The clocks go from 02:00 to 03:00."""
    sessions = {"timezone": "America/New_York", "hours": "01:00-04:00", "days": ["sat", "sun"]}
    assert outside(find, edges("2026-03-07T06:00", "2026-03-07T09:00"), sessions) == [0, 3, 4]
    # Two hours long instead of three
    assert outside(find, edges("2026-03-08T06:00", "2026-03-08T08:00"), sessions) == [0, 3, 4]


def test_half_day_and_holiday(find: Finder) -> None:
    assert outside(find, edges("2026-11-27T14:30", "2026-11-27T18:00"), "XNYS") == [0, 3, 4]
    thanksgiving = [at("2026-11-26T14:30"), at("2026-11-26T18:00")]
    assert outside(find, [*thanksgiving], "XNYS") == [0, 1]
    assert outside(find, [*thanksgiving], "XLON") == [1]  # Open in London until 16:30


def test_the_lunch_break_in_tokyo(find: Finder) -> None:
    morning = edges("2026-03-02T00:00", "2026-03-02T02:30")
    afternoon = edges("2026-03-02T03:30", "2026-03-02T06:30")
    assert outside(find, morning + afternoon, "XTKS") == [0, 3, 4, 5, 8, 9]
    assert outside(find, morning + afternoon, "XTKS", include_close=True) == [0, 4, 5, 9]


def test_a_market_that_never_closes(find: Finder) -> None:
    midnight = at("2026-03-08T00:00")
    assert outside(find, [midnight - 1, midnight, midnight + 1], "24/7") == []


def test_times_no_calendar_covers(find: Finder) -> None:
    assert outside(find, [0, None, -(2**63), at("2026-03-06T15:00")], "XNYS") == [0, 2]


def test_what_a_finding_says(find: Finder) -> None:
    data = pl.DataFrame(
        {
            "ts": [at("2026-03-09T11:00"), -(2**62)],
            "symbol": ["A", "A"],
            "price": [1.0, 1.0],
            "size": [1.0, 1.0],
        }
    )
    early, ancient = find("out_of_session", data, sessions="XNYS")
    assert early["close_ns"] == at("2026-03-06T21:00")
    describe = get_check("out_of_session").describe
    assert describe(early) == (
        "the market closed at 2026-03-06T21:00:00.000000000Z and had not opened again"
    )
    assert describe(ancient) == "no session is known before this time"


def test_it_needs_sessions(find: Finder) -> None:
    with pytest.raises(ConfigError, match="needs sessions"):
        outside(find, [0], None)
