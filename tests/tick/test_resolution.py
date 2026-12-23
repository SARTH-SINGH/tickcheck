"""`timestamp_resolution`, on both engines."""

from datetime import UTC, datetime
from typing import Any

import polars as pl
import pytest
from conftest import Finder, find_on_both

from tickcheck.checks import get_check
from tickcheck.checks.base import Everything, Rows
from tickcheck.model import NS_PER_UNIT, ConfigError, TimeUnit

NOON = int(datetime(2026, 3, 9, 12, tzinfo=UTC).timestamp()) * 10**9
UNITS: list[TimeUnit] = ["d", "s", "ms", "us", "ns"]


def trades(times: list[int | None], symbols: list[str | None] | None = None) -> pl.DataFrame:
    n = len(times)
    return pl.DataFrame(
        {
            "ts": pl.Series(times, dtype=pl.Int64),
            "symbol": pl.Series(symbols or ["A"] * n, dtype=pl.String),
            "price": [1.0] * n,
            "size": [1.0] * n,
        }
    )


def findings(find: Finder, data: pl.DataFrame, **params: Any) -> list[tuple[Any, ...]]:
    got = find("timestamp_resolution", data, **params)
    return [(v["row"], v["likely_unit"], v["actual_unit"]) for v in got]


def test_ms_stored_as_ns_detected(find: Finder) -> None:
    data = trades([NOON, NOON // 10**6, NOON + 1])
    assert findings(find, data) == [(1, "ms", None)]


# The others don't fit in 64 bits, and are refused when the data is read.
MIXES = [
    (real, stored)
    for real in UNITS
    for stored in UNITS
    if NOON // NS_PER_UNIT[real] * NS_PER_UNIT[stored] < 2**63
]


@pytest.mark.parametrize(("real", "stored"), MIXES)
def test_every_mix_of_units_is_named(real: TimeUnit, stored: TimeUnit) -> None:
    """Numbers that count `real`, read as if they counted `stored`."""
    data = trades([NOON // NS_PER_UNIT[real]])
    found = find_on_both("timestamp_resolution", data, "trades", None, {}, stored).violations
    assert found["likely_unit"].to_list() == ([] if real == stored else [real])


def test_the_first_and_last_plausible_time(find: Finder) -> None:
    low, high = NOON, NOON + 10
    times = [low - 1, low, high, high + 1]
    params = {"earliest": "2026-03-09T12:00:00Z", "latest": "2026-03-09T12:00:00.00000001Z"}
    assert findings(find, trades(times), **params) == [(0, None, None), (3, None, None)]


def test_times_that_fit_no_unit(find: Finder) -> None:
    data = trades([0, -1, -(2**63), 2**63 - 1, None])
    assert findings(find, data) == [(row, None, None) for row in range(4)]


def test_a_unit_is_named_only_if_it_really_fits(find: Finder) -> None:
    """1 s and 5 s are outside these limits, 2 s and 4 s are inside."""
    params = {"earliest": "1970-01-01T00:00:01.5Z", "latest": "1970-01-01T00:00:04.5Z"}
    got = findings(find, trades([1, 2, 4, 5]), **params)
    assert got == [(0, None, None), (1, "s", None), (2, "s", None), (3, None, None)]


def test_a_row_without_a_symbol_is_judged(find: Finder) -> None:
    assert findings(find, trades([0, NOON], [None, "A"])) == [(0, None, None)]


def test_times_coarser_than_expected_are_reported_once(find: Finder) -> None:
    whole = [NOON, NOON + 3 * 10**9, NOON + 10**9]
    assert findings(find, trades(whole)) == []
    assert findings(find, trades(whole), expected_unit="s") == []
    assert findings(find, trades(whole), expected_unit="ms") == [(0, None, "s")]
    finer = [*whole, NOON + 10**6]
    assert findings(find, trades(finer), expected_unit="ms") == []
    assert findings(find, trades(finer), expected_unit="ns") == [(0, None, "ms")]


def test_only_plausible_times_say_how_fine_they_are(find: Finder) -> None:
    data = trades([None, 7, NOON, NOON + 10**9], [None, "A", None, "B"])
    [wrong, coarse] = find("timestamp_resolution", data, expected_unit="us")
    assert (wrong["row"], wrong["actual_unit"]) == (1, None)
    assert (coarse["row"], coarse["symbol"], coarse["actual_unit"]) == (2, None, "s")
    assert findings(find, trades([7]), expected_unit="us") == [(0, None, None)]


def test_whole_days(find: Finder) -> None:
    midnight = NOON // NS_PER_UNIT["d"] * NS_PER_UNIT["d"]
    data = trades([midnight, midnight + NS_PER_UNIT["d"]])
    assert findings(find, data, expected_unit="s") == [(0, None, "d")]
    assert findings(find, data, expected_unit="d") == []


def test_limits_in_the_wrong_order_are_refused(find: Finder) -> None:
    with pytest.raises(ConfigError, match="earliest is after latest"):
        find("timestamp_resolution", trades([1]), earliest="2027-01-01", latest="2026-01-01")


@pytest.mark.parametrize(
    ("likely", "actual", "message"),
    [
        ("ms", None, "1970-01-01T00:00:00.000000007Z is not plausible, but it is if ts counts ms"),
        (None, None, "1970-01-01T00:00:00.000000007Z is not plausible"),
        (None, "s", "every plausible time is a whole number of s"),
    ],
)
def test_resolution_messages(likely: str | None, actual: str | None, message: str) -> None:
    found = {"row": 0, "symbol": "A", "ts_ns": 7, "likely_unit": likely, "actual_unit": actual}
    assert get_check("timestamp_resolution").describe(found) == message


def test_only_the_expected_unit_needs_all_of_the_data() -> None:
    check = get_check("timestamp_resolution")
    assert check.lookback(check.Params()) == Rows(0)
    expected = check.Params.model_validate({"expected_unit": "ms"})
    assert check.lookback(expected) == Everything()
