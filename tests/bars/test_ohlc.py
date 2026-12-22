"""`ohlc_consistency`, on both engines."""

import math
from typing import Any

import polars as pl
import pytest
from conftest import Finder

from tickcheck.checks import get_check

COLUMNS = ("open", "high", "low", "close", "volume")


def bars(*rows: tuple[float | None, ...]) -> pl.DataFrame:
    schema = {"ts": pl.Int64, "symbol": pl.String, **dict.fromkeys(COLUMNS, pl.Float64)}
    return pl.DataFrame([(at, "A", *row) for at, row in enumerate(rows)], schema, orient="row")


def rules(find: Finder, *row: float | None) -> list[str]:
    found = find("ohlc_consistency", bars(row), kind="bars")
    assert len(found) <= 1
    return [rule for violation in found for rule in violation["rules"].split(", ")]


@pytest.mark.parametrize(
    "row",
    [
        (10.0, 12.0, 9.0, 11.0, 5.0),
        (10.0, 10.0, 10.0, 10.0, 5.0),
        (10.0, 12.0, 9.0, 11.0, 0.0),
        (10.0, 12.0, 9.0, 11.0, -0.0),
        (9.0, 12.0, 9.0, 12.0, 1.0),
        (-2.0, -1.0, -3.0, -2.0, 1.0),
    ],
    ids=["normal", "all equal", "no volume", "minus zero", "at the ends", "negative prices"],
)
def test_bars_that_hold(find: Finder, row: tuple[float, ...]) -> None:
    assert rules(find, *row) == []


@pytest.mark.parametrize(
    ("row", "broken"),
    [
        ((8.0, 12.0, 9.0, 11.0, 1.0), ["low <= open"]),
        ((10.0, 12.0, 9.0, 8.0, 1.0), ["low <= close"]),
        ((13.0, 12.0, 9.0, 11.0, 1.0), ["open <= high"]),
        ((10.0, 12.0, 9.0, 13.0, 1.0), ["close <= high"]),
        ((10.0, 12.0, 9.0, 11.0, -1.0), ["volume >= 0"]),
        ((10.0, 12.0, 9.0, math.nextafter(12, 13), 1.0), ["close <= high"]),
    ],
)
def test_each_rule_is_named(find: Finder, row: tuple[float, ...], broken: list[str]) -> None:
    assert rules(find, *row) == broken


def test_a_row_that_breaks_several_rules_is_reported_once_with_all(find: Finder) -> None:
    assert rules(find, 10.0, 12.0, 9.0, 13.0, -1.0) == ["close <= high", "volume >= 0"]
    # High and low swapped.
    assert rules(find, 10.0, 9.0, 12.0, 11.0, 1.0) == [
        "low <= high",
        "low <= open",
        "low <= close",
        "open <= high",
        "close <= high",
    ]


def test_a_missing_value_hides_only_its_own_rules(find: Finder) -> None:
    assert rules(find, None, 12.0, 9.0, 13.0, 1.0) == ["close <= high"]
    assert rules(find, None, 9.0, 12.0, None, 1.0) == ["low <= high"]
    assert rules(find, 10.0, 12.0, None, 11.0, None) == []
    assert rules(find, None, None, None, None, -1.0) == ["volume >= 0"]
    assert rules(find, 10.0, math.nan, 9.0, 11.0, 1.0) == []


def test_the_finding_has_the_whole_bar_and_says_what_is_wrong(find: Finder) -> None:
    row = (10.0, 12.0, 9.0, 13.0, -1.0)
    good = (10.0, 12.0, 9.0, 11.0, 5.0)
    found: list[dict[str, Any]] = find("ohlc_consistency", bars(good, row), kind="bars")
    assert [(v["row"], v["symbol"], v["ts_ns"]) for v in found] == [(1, "A", 1)]
    assert tuple(found[0][name] for name in COLUMNS) == row
    message = get_check("ohlc_consistency").describe(found[0])
    assert message == "close 13.0 is above high 12.0, volume -1.0 is negative"
