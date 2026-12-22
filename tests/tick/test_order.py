"""`monotonic_timestamps` and `duplicate_rows`, on both engines."""

from typing import Any

import polars as pl
import pytest
from conftest import Finder

from tickcheck.checks import get_check
from tickcheck.model import KINDS, ConfigError, Kind

SCHEMA = {"ts": pl.Int64, "symbol": pl.String, "price": pl.Float64, "size": pl.Float64}


def trades(rows: list[tuple[Any, ...]], **more: list[Any]) -> pl.DataFrame:
    """Rows of (ts, symbol) or (ts, symbol, price, size)."""
    full = [(*row, 1.0, 1.0)[:4] for row in rows]
    return pl.DataFrame(full, schema=SCHEMA, orient="row").with_columns(
        pl.Series(name, values) for name, values in more.items()
    )


# ---------------------------------------------------------------- monotonic_timestamps


def backwards(find: Finder, rows: list[tuple[Any, ...]], **params: Any) -> list[tuple[int, int]]:
    got = find("monotonic_timestamps", trades(rows), **params)
    return [(v["row"], v["previous_ts_ns"]) for v in got]


def test_only_the_row_that_steps_back_is_found(find: Finder) -> None:
    """The rows after it are fine again, although they are before the highest time so far."""
    assert backwards(find, [(10, "A"), (20, "A"), (5, "A"), (6, "A"), (30, "A")]) == [(2, 20)]


def test_equal_times_count_only_when_strict(find: Finder) -> None:
    rows = [(10, "A"), (10, "A"), (11, "A"), (9, "A")]
    assert backwards(find, rows) == [(3, 11)]
    assert backwards(find, rows, strict=True) == [(1, 10), (3, 11)]


def test_symbols_are_compared_with_themselves(find: Finder) -> None:
    rows = [(10, "A"), (5, "B"), (11, "A"), (6, "B"), (10, "A"), (7, "B")]
    assert backwards(find, rows) == [(4, 11)]
    assert backwards(find, rows, strict=True) == [(4, 11)]


def test_rows_without_a_time_or_symbol_are_passed_over(find: Finder) -> None:
    rows = [(10, "A"), (None, "A"), (9, "A"), (8, None), (7, None)]
    assert backwards(find, rows) == [(2, 10)]


def test_times_at_the_ends_of_64_bits(find: Finder) -> None:
    low, high = -(2**63), 2**63 - 1
    assert backwards(find, [(high, "A"), (low, "A"), (high, "A")]) == [(1, high)]


@pytest.mark.parametrize(
    ("ts", "message"),
    [(20, "at the same time as the previous row"), (15, "5ns before the previous row")],
)
def test_order_messages(ts: int, message: str) -> None:
    check = get_check("monotonic_timestamps")
    assert check.describe({"row": 1, "symbol": "A", "ts_ns": ts, "previous_ts_ns": 20}) == message


# ---------------------------------------------------------------- duplicate_rows


def repeats(find: Finder, data: pl.DataFrame, **params: Any) -> list[tuple[int, int]]:
    return [(v["row"], v["first_row"]) for v in find("duplicate_rows", data, **params)]


def test_every_copy_but_the_first_is_found(find: Finder) -> None:
    row = (10, "A", 5.0, 1.0)
    assert repeats(find, trades([row, (11, "A"), row, row])) == [(2, 0), (3, 0)]


def test_a_difference_in_any_column_is_enough(find: Finder) -> None:
    rows = [(10, "A", 5.0, 1.0), (11, "A", 5.0, 1.0), (10, "B", 5.0, 1.0), (10, "A", 5.0, 2.0)]
    assert repeats(find, trades(rows)) == []
    assert repeats(find, trades([rows[0]] * 2, trade_id=["1", "2"])) == []


def test_missing_values_in_a_key_are_equal(find: Finder) -> None:
    rows = [(10, "A", None, 1.0), (10, "A", float("nan"), 1.0), (10, "A", 0.0, 1.0)]
    assert repeats(find, trades(rows)) == [(1, 0)]
    assert repeats(find, trades([(None, None, 1.0, 1.0)] * 2)) == [(1, 0)]


def test_a_chosen_key_is_compared_within_a_symbol(find: Finder) -> None:
    rows = [(1, "A"), (2, "A"), (3, "B"), (4, "B")]
    data = trades(rows, trade_id=["7", "7", "7", "8"])
    assert repeats(find, data, key=["trade_id"]) == [(1, 0)]
    assert repeats(find, data, key=["symbol", "trade_id"]) == [(1, 0)]
    assert repeats(find, data, key=["ts"]) == []


def test_rows_without_any_part_of_the_key_are_not_judged(find: Finder) -> None:
    """Otherwise every trade of a feed without ids would repeat the first."""
    rows = [(1, "A"), (2, "A"), (3, "A"), (4, "A")]
    data = trades(rows, trade_id=[None, None, "7", "7"])
    assert repeats(find, data, key=["trade_id"]) == [(3, 2)]


def test_ids_above_2_to_the_53_stay_exact(find: Finder) -> None:
    data = trades([(1, "A")] * 3, seq=[2**53, 2**53 + 1, 2**53 + 1])
    assert repeats(find, data) == [(2, 1)]


@pytest.mark.parametrize("kind", KINDS)
def test_a_key_must_be_columns_of_the_kind(find: Finder, kind: Kind) -> None:
    data = trades([(1, "A")], bid=[1.0], ask=[1.0], bid_size=[1.0], ask_size=[1.0], side=["bid"])
    data = data.with_columns(open=1.0, high=1.0, low=1.0, close=1.0, volume=1.0)
    with pytest.raises(ConfigError, match=r"'ts_ns' is not a column of .* Use ts, symbol, "):
        find("duplicate_rows", data, kind=kind, key=["ts_ns"])


def test_duplicate_message() -> None:
    violation = {"row": 4, "symbol": "A", "ts_ns": 1, "first_row": 2}
    assert get_check("duplicate_rows").describe(violation) == "same as row 2"
