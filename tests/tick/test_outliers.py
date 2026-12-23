"""`outlier_prints`, on both engines."""

import statistics
from typing import Any

import numpy as np
import polars as pl
import pytest
from conftest import Finder

from tickcheck.checks import get_check
from tickcheck.model import ConfigError


def trades(prices: list[float | None], symbols: list[str] | None = None) -> pl.DataFrame:
    n = len(prices)
    return pl.DataFrame(
        {"ts": range(n), "symbol": symbols or ["A"] * n, "price": prices, "size": [1.0] * n},
        schema_overrides={"price": pl.Float64},
    )


def outliers(find: Finder, data: pl.DataFrame, **params: Any) -> list[int]:
    return [v["row"] for v in find("outlier_prints", data, **params)]


def by_hand(
    prices: list[float], window: int, k: float, floor: float, min_trades: int
) -> list[tuple[int, float, float]]:
    """The definition, one trade at a time."""
    found = []
    for at, price in enumerate(prices):
        past = prices[max(0, at - window) : at]
        if len(past) < min_trades:
            continue
        median = statistics.median(past)
        mad = statistics.median(abs(other - median) for other in past)
        allowed = k * 1.4826 * max(mad, floor * abs(median))
        if abs(price - median) > allowed:
            found.append((at, median, allowed))
    return found


NORMAL = [100.0, 100.1, 99.9, 100.2, 99.8] * 10


def test_a_far_away_price_is_found(find: Finder) -> None:
    [found] = find("outlier_prints", trades([*NORMAL, 110.0, 100.0]))
    assert (found["row"], found["price"], found["median"]) == (50, 110.0, 100.0)


@pytest.mark.parametrize("window", [1, 2, 7, 10, 50])
def test_the_same_as_working_it_out_by_hand(find: Finder, window: int) -> None:
    rng = np.random.default_rng(window)
    prices = rng.normal(0, 1, 400) * rng.choice([1, 1, 1, 30], 400)
    # A limit so low that every step of the window matters, and windows that aren't full
    params = {"window": window, "k": 0.5, "floor": 0.01, "min_trades": min(window, 5)}
    got = find("outlier_prints", trades(prices.tolist()), **params)
    expected = by_hand(prices.tolist(), window, 0.5, 0.01, min(window, 5))
    assert len(expected) > 100
    assert [(v["row"], v["median"], v["allowed"]) for v in got] == expected


def test_a_trade_is_not_in_its_own_window(find: Finder) -> None:
    """With itself in the window, the median would be 2 and the distance 1."""
    [found] = find("outlier_prints", trades([1.0, 3.0]), window=1, min_trades=1, k=1, floor=0.1)
    assert (found["row"], found["median"]) == (1, 1.0)


def test_a_flat_price_uses_the_floor(find: Finder) -> None:
    """The spread is 0, so without a floor any change at all would be an outlier."""
    flat = [100.0] * 30
    params = {"k": 10, "floor": 0.001}  # 10 x 1.4826 x 0.1 = 1.4826
    assert outliers(find, trades([*flat, 101.4, 98.6]), **params) == []
    assert outliers(find, trades([*flat, 101.5, 98.5]), **params) == [30, 31]
    assert outliers(find, trades([*flat, 100.01]), k=10, floor=0) == [30]
    assert outliers(find, trades([*flat, 100.0]), k=10, floor=0) == []


def test_the_first_trades_are_not_judged(find: Finder) -> None:
    assert outliers(find, trades([100.0] * 19 + [500.0])) == []
    assert outliers(find, trades([100.0] * 20 + [500.0])) == [20]
    assert outliers(find, trades([100.0, 100.0, 500.0]), min_trades=2) == [2]


def test_two_outliers_in_a_row(find: Finder) -> None:
    assert outliers(find, trades([*NORMAL, 110.0, 110.0, 100.0])) == [50, 51]


def test_a_trade_without_a_price_takes_no_place_in_the_window(find: Finder) -> None:
    prices = [100.0, None, 100.0, float("nan"), 500.0]
    assert outliers(find, trades(prices), window=2, min_trades=2) == [4]
    assert outliers(find, trades(prices), window=3, min_trades=3) == []


def test_symbols_have_their_own_prices(find: Finder) -> None:
    data = trades([100.0, 5.0] * 25 + [5.0, 5.0], ["A", "B"] * 26)
    assert outliers(find, data) == [50]


def test_negative_prices_have_a_floor_too(find: Finder) -> None:
    params = {"k": 10, "floor": 0.001}
    assert outliers(find, trades([-100.0] * 30 + [-101.4]), **params) == []
    assert outliers(find, trades([-100.0] * 30 + [-101.5]), **params) == [30]


def test_prices_near_the_largest_float(find: Finder) -> None:
    """The sum of two of them is too large for a float, but their middle isn't."""
    prices = [1e308] * 30 + [100.0] * 30
    # The old price stays the middle until 25 of the last 50 trades are at the new one.
    assert outliers(find, trades(prices)) == list(range(30, 55))
    high = [1.7e308, 1.6e308] * 30
    assert outliers(find, trades(high), min_trades=50) == []
    [found] = find("outlier_prints", trades([*high, -1.7e308]), min_trades=50)
    assert found["median"] == pytest.approx(1.65e308)


def test_a_window_smaller_than_the_least_trades_is_refused(find: Finder) -> None:
    with pytest.raises(ConfigError, match="min_trades is 20, more than the window of 10"):
        outliers(find, trades([1.0]), window=10)


def test_outlier_message() -> None:
    found = {"row": 1, "symbol": "A", "ts_ns": 0}
    found |= {"price": 1010.0, "median": 101.0, "allowed": 5.25}
    message = "price 1010.0 is 909 from the median 101.0 of the trades before it, 5.25 is allowed"
    assert get_check("outlier_prints").describe(found) == message
