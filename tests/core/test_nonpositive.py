"""`nonpositive_values`, on both engines."""

from typing import Any

import polars as pl
import pytest
from conftest import Finder

from tickcheck.model import ConfigError


def trades(price: list[Any], size: list[Any]) -> pl.DataFrame:
    n = len(price)
    schema = {"ts": pl.Int64, "symbol": pl.String, "price": pl.Float64, "size": pl.Float64}
    return pl.DataFrame(
        {"ts": range(n), "symbol": ["A"] * n, "price": price, "size": size}, schema=schema
    )


def test_zero_and_negative_values_are_found(find: Finder) -> None:
    got = find("nonpositive_values", trades([1.0, 0.0, -2.0, 1e-300], [1.0, 1.0, 1.0, -0.0]))
    assert [(v["row"], v["column"], v["value"]) for v in got] == [
        (1, "price", 0.0),
        (2, "price", -2.0),
        (3, "size", 0.0),
    ]


def test_a_row_is_reported_once_with_its_first_bad_column(find: Finder) -> None:
    got = find("nonpositive_values", trades([-1.0], [-2.0]))
    assert [(v["column"], v["value"]) for v in got] == [("price", -1.0)]


def test_a_missing_value_does_not_hide_another(find: Finder) -> None:
    got = find("nonpositive_values", trades([-1.0, None, None], [None, -2.0, None]))
    assert [(v["row"], v["column"]) for v in got] == [(0, "price"), (1, "size")]


def test_size_zero_is_fine_in_a_book_only(find: Finder) -> None:
    book = trades([1.0, 1.0, 0.0], [0.0, -1.0, 1.0]).with_columns(side=pl.lit("bid"))
    got = find("nonpositive_values", book, kind="book_l2")
    assert [(v["row"], v["column"]) for v in got] == [(1, "size"), (2, "price")]


def test_bars_check_prices_and_not_volume(find: Finder) -> None:
    bar = {"ts": [1], "symbol": ["A"], "open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0]}
    data = pl.DataFrame({**bar, "volume": [0.0]})
    assert find("nonpositive_values", data, kind="bars") == []
    assert len(find("nonpositive_values", data, kind="bars", columns=["volume"])) == 1


def test_only_the_chosen_columns(find: Finder) -> None:
    assert find("nonpositive_values", trades([-1.0], [1.0]), columns=["size"]) == []


@pytest.mark.parametrize("column", ["bid", "side", "row"])
def test_a_column_that_is_not_a_number_of_the_kind(find: Finder, column: str) -> None:
    with pytest.raises(ConfigError, match=column):
        find("nonpositive_values", trades([1.0], [1.0]), columns=[column])
