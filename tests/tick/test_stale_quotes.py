"""`stale_quotes`, on both engines."""

from typing import Any

import polars as pl
import pytest
from conftest import Finder

from tickcheck.checks import get_check
from tickcheck.checks.base import Everything, Rows
from tickcheck.model import ConfigError

SECOND = 10**9


def quotes(times: list[str] | list[int], symbols: list[str] | None = None) -> pl.DataFrame:
    n = len(times)
    prices = {"bid": [1.0] * n, "bid_size": [1.0] * n, "ask": [1.1] * n, "ask_size": [1.0] * n}
    data = pl.DataFrame({"ts": times, "symbol": symbols or ["A"] * n, **prices})
    if data.schema["ts"] == pl.String:
        data = data.with_columns(pl.col("ts").str.to_datetime(time_unit="ns", time_zone="UTC"))
    return data


def silences(
    find: Finder, data: pl.DataFrame, sessions: Any = "XNYS", **params: Any
) -> list[tuple[int, float, bool]]:
    """(row, seconds, whether it's the time up to the end)."""
    got = find("stale_quotes", data, kind="quotes", sessions=sessions, **params)
    return [(v["row"], v["gap_ns"] / SECOND, v["at_end"]) for v in got]


def test_a_gap_exactly_at_the_limit_is_fine(find: Finder) -> None:
    data = quotes([0, 60 * SECOND, 120 * SECOND + 1])
    assert silences(find, data, None, max_gap="60s") == [(2, 60.000000001, False)]
    assert silences(find, data, None) == [(2, 60.000000001, False)]
    assert silences(find, data, None, max_gap="61s") == []


def test_staleness_measured_in_event_time_not_wall_time(find: Finder) -> None:
    """Old recordings are not stale because they are old, and closed hours don't count."""
    recorded_long_ago = quotes(["2015-03-05T20:59:30Z", "2015-03-05T21:00:00Z"])
    assert silences(find, recorded_long_ago) == []
    # 30 s before Thursday's close, then 31 s after Friday's open: 61 s of open market
    overnight = quotes(["2026-03-05T20:59:30Z", "2026-03-06T14:30:30Z", "2026-03-06T14:31:31Z"])
    assert silences(find, overnight) == [(2, 61.0, False)]
    late = quotes(["2026-03-05T20:59:30Z", "2026-03-06T14:30:31Z"])
    assert silences(find, late) == [(1, 61.0, False)]


def test_a_weekend_with_a_clock_change(find: Finder) -> None:
    """New York opens at 14:30 UTC on Friday 6 March 2026 and at 13:30 on Monday."""
    friday = "2026-03-06T20:59:40Z"
    assert silences(find, quotes([friday, "2026-03-09T13:30:40Z"])) == []
    assert silences(find, quotes([friday, "2026-03-09T13:31:00Z"])) == [(1, 80.0, False)]


def test_a_whole_session_without_quotes(find: Finder) -> None:
    data = quotes(["2026-03-05T20:59:00Z", "2026-03-09T13:30:00Z"])
    assert silences(find, data) == [(1, 60 + 6.5 * 3600, False)]


def test_without_sessions_the_market_never_closes(find: Finder) -> None:
    data = quotes(["2026-03-05T21:00:00Z", "2026-03-06T14:30:00Z"])
    assert silences(find, data, None) == [(1, 17.5 * 3600, False)]
    assert silences(find, data, "24/7") == [(1, 17.5 * 3600, False)]


def test_the_time_after_the_last_quote_counts_with_an_end(find: Finder) -> None:
    times = ["2026-03-05T20:00:00Z", "2026-03-05T20:00:30Z", "2026-03-05T20:00:40Z"]
    data = quotes(times, ["A", "B", "A"])
    assert silences(find, data) == []
    assert silences(find, data, end="2026-03-05T20:01:30Z") == []
    assert silences(find, data, end="2026-03-05T20:01:35Z") == [(1, 65.0, True)]
    # The market closes at 21:00, so the night adds nothing.
    until_close = [(1, 3570.0, True), (2, 3560.0, True)]
    assert silences(find, data, end="2026-03-05T21:00:00Z") == until_close
    assert silences(find, data, end="2026-03-06T14:00:00Z") == until_close
    assert silences(find, data, end="2026-03-05T19:00:00Z") == []


def test_a_quote_can_be_late_and_the_last(find: Finder) -> None:
    data = quotes([0, 100 * SECOND])
    got = silences(find, data, None, end="1970-01-01T00:05:00Z")
    assert got == [(1, 100.0, False), (1, 200.0, True)]


def test_an_end_far_from_the_data_is_refused(find: Finder) -> None:
    data = quotes(["2026-03-05T20:00:00Z"])
    with pytest.raises(ConfigError, match=r"checks.stale_quotes: end: 2031-.* too far"):
        silences(find, data, end="2031-01-01T00:00:00Z")


def test_symbols_wait_for_themselves(find: Finder) -> None:
    data = quotes([0, 1, 90 * SECOND, 50 * SECOND], ["A", "B", "A", "B"])
    assert silences(find, data, None) == [(2, 90.0, False)]


def test_a_step_back_is_not_a_gap(find: Finder) -> None:
    data = quotes([100 * SECOND, 10 * SECOND, 20 * SECOND])
    assert silences(find, data, None) == []


def test_a_gap_longer_than_64_bits_can_hold(find: Finder) -> None:
    """The smallest number is what a missing time often becomes in other libraries."""
    data = quotes([-(2**63), 2**62])
    [found] = find("stale_quotes", data, kind="quotes")
    assert found["gap_ns"] == 2**63 - 1


def test_stale_messages() -> None:
    check = get_check("stale_quotes")
    found = {"row": 1, "symbol": "A", "ts_ns": 0, "gap_ns": 42_500_000_000, "at_end": False}
    assert check.describe(found) == "42.5s of open market since the previous quote"
    at_end = found | {"at_end": True}
    assert check.describe(at_end) == "no quote after this one in 42.5s of open market"


def test_only_the_last_quote_needs_all_of_the_data() -> None:
    check = get_check("stale_quotes")
    assert check.lookback(check.Params()) == Rows(1)
    ended = check.Params.model_validate({"end": "2026-03-06"})
    assert check.lookback(ended) == Everything()
