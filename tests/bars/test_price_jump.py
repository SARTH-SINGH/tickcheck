"""`price_jump`, on both engines."""

import math
from itertools import pairwise

import polars as pl
import pytest
from conftest import Finder

from tickcheck.checks import get_check
from tickcheck.checks.bars.price_jump import SPLITS, TOLERANCE
from tickcheck.model import ConfigError


def closes(*values: float | None, symbols: str | None = None) -> pl.DataFrame:
    prices = pl.Series(values, dtype=pl.Float64)
    names = list(symbols or "A" * len(values))
    return pl.DataFrame({"ts": range(len(values)), "symbol": names}).with_columns(
        *(prices.alias(name) for name in ("open", "high", "low", "close")), volume=pl.lit(1.0)
    )


def jumps(find: Finder, *values: float | None, **params: float) -> list[tuple[int, str | None]]:
    found = find("price_jump", closes(*values), kind="bars", **params)
    return [(v["row"], v["split"]) for v in found]


@pytest.mark.parametrize(
    ("before", "after", "split"),
    [
        (100.0, 50.0, "2:1"),
        (100.0, 51.5, "2:1"),
        (3.0, 30.0, "1:10"),
        (90.0, 60.0, "3:2"),
        (100.0, 80.0, "5:4"),
        (700.0, 100.0, "7:1"),
        (100.0, 135.0, None),
        (100.0, 57.0, None),
        (100.0, 0.001, None),
    ],
)
def test_a_split_is_named(find: Finder, before: float, after: float, split: str | None) -> None:
    assert jumps(find, before, before, after, after) == [(2, split)]


def test_small_moves_are_fine(find: Finder) -> None:
    assert jumps(find, 100.0, 119.0, 100.0, 85.0) == []


@pytest.mark.parametrize("ratio", [1.5, 2.0, 3.0, 5.0, 7.0, 10.0, 0.75, 0.5, 0.3, 0.1])
def test_exactly_at_the_limit_is_fine(find: Finder, ratio: float) -> None:
    limit = abs(math.log(ratio))
    further = ratio * (1 + 1e-12) if ratio > 1 else ratio * (1 - 1e-12)
    assert jumps(find, 1.0, ratio, threshold=limit) == []
    assert len(jumps(find, 1.0, further, threshold=limit)) == 1


def test_a_missing_close_is_skipped_and_the_jump_over_it_is_found(find: Finder) -> None:
    assert jumps(find, 100.0, None, 50.0) == [(2, "2:1")]
    assert jumps(find, 100.0, math.nan, 101.0) == []


def test_symbols_are_separate_and_the_first_bar_has_nothing_before_it(find: Finder) -> None:
    data = closes(100.0, 5.0, 100.0, 5.0, 10.0, symbols="ABABB")
    found = find("price_jump", data, kind="bars")
    assert [(v["row"], v["symbol"]) for v in found] == [(4, "B")]


def test_a_close_without_a_logarithm_is_left_to_another_check(find: Finder) -> None:
    assert jumps(find, 100.0, 0.0, 100.0, -5.0, -50.0, 100.0) == []


def test_huge_and_tiny_prices(find: Finder) -> None:
    assert jumps(find, 1e-300, 1e300, 1e-300) == [(1, None), (2, None)]


def test_no_two_splits_can_match_one_move() -> None:
    factors = sorted(SPLITS.values())
    for lower, higher in pairwise(factors):
        assert lower * (1 + TOLERANCE) < higher * (1 - TOLERANCE)


def test_what_a_finding_says(find: Finder) -> None:
    split, other = find("price_jump", closes(100.0, 50.0, 65.0), kind="bars")
    assert (split["previous_close"], split["close"]) == (100.0, 50.0)
    describe = get_check("price_jump").describe
    assert describe(split) == "close went from 100.0 to 50.0 (x0.5), like a 2:1 split"
    assert describe(other) == "close went from 50.0 to 65.0 (x1.3)"


@pytest.mark.parametrize("threshold", [0, -1, 701, math.nan])
def test_limits_that_make_no_sense(find: Finder, threshold: float) -> None:
    with pytest.raises(ConfigError, match="threshold"):
        jumps(find, 1.0, threshold=threshold)
