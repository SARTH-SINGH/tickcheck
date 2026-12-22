"""`crossed_book` and `locked_book`, on both engines."""

from typing import Any

import polars as pl
import pytest
from conftest import Finder

from tickcheck.checks import get_check


def quotes(rows: list[tuple[Any, ...]]) -> pl.DataFrame:
    """Rows of (bid, bid_size, ask, ask_size)."""
    names = ["bid", "bid_size", "ask", "ask_size"]
    frame = pl.DataFrame(rows, schema=dict.fromkeys(names, pl.Float64), orient="row")
    return frame.with_columns(ts=pl.int_range(pl.len()), symbol=pl.lit("A"))


def book(rows: list[tuple[Any, ...]]) -> pl.DataFrame:
    """Rows of (ts, symbol, side, price, size)."""
    schema = {
        "ts": pl.Int64,
        "symbol": pl.String,
        "side": pl.String,
        "price": pl.Float64,
        "size": pl.Float64,
    }
    return pl.DataFrame(rows, schema=schema, orient="row")


def both(
    find: Finder, data: pl.DataFrame, kind: Any
) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    """What is crossed and what is locked, as (row, bid, ask)."""
    crossed, locked = (
        [(v["row"], v["bid"], v["ask"]) for v in find(name, data, kind=kind)]
        for name in ("crossed_book", "locked_book")
    )
    return crossed, locked


def test_quotes(find: Finder) -> None:
    data = quotes([(1.0, 1, 1.1, 1), (1.1, 1, 1.1, 1), (1.2, 1, 1.1, 1), (0.3, 1, 0.1 + 0.2, 1)])
    assert both(find, data, "quotes") == ([(2, 1.2, 1.1)], [(1, 1.1, 1.1)])


def test_a_quote_with_one_side_empty(find: Finder) -> None:
    """An empty side is sent as nothing, or as a size of 0 with any price."""
    data = quotes([(2.0, 1, None, 1), (None, 1, 1.0, 1), (2.0, 1, 0.0, 0), (2.0, 0, 1.0, 1)])
    assert both(find, data, "quotes") == ([], [])
    assert both(find, quotes([(0.0, 0, 0.0, 0)]), "quotes") == ([], [])


def test_a_quote_without_sizes_is_still_judged(find: Finder) -> None:
    data = quotes([(2.0, None, 1.0, None), (1.0, None, 1.0, 1)])
    assert both(find, data, "quotes") == ([(0, 2.0, 1.0)], [(1, 1.0, 1.0)])


def test_a_snapshot_is_reported_once_at_its_first_row(find: Finder) -> None:
    data = book(
        [
            (1, "A", "ask", 1.2, 1),
            (1, "A", "ask", 1.1, 1),
            (1, "A", "bid", 1.0, 1),
            (2, "A", "bid", 1.0, 1),
            (2, "A", "bid", 1.3, 1),
            (2, "A", "ask", 1.2, 1),
            (2, "A", "ask", 1.1, 1),
            (3, "A", "bid", 1.1, 1),
            (3, "A", "ask", 1.1, 1),
        ]
    )
    assert both(find, data, "book_l2") == ([(3, 1.3, 1.1)], [(7, 1.1, 1.1)])


def test_an_empty_level_at_the_best_price_is_ignored(find: Finder) -> None:
    data = book(
        [
            (1, "A", "bid", 9.0, 0),
            (1, "A", "bid", 1.0, 1),
            (1, "A", "ask", 1.1, 1),
            (2, "A", "bid", 9.0, 0),
            (2, "A", "bid", 1.2, 1),
            (2, "A", "ask", 0.5, 0),
            (2, "A", "ask", 1.1, 1),
        ]
    )
    assert both(find, data, "book_l2") == ([(3, 1.2, 1.1)], [])


def test_a_snapshot_with_one_side_empty(find: Finder) -> None:
    data = book([(1, "A", "bid", 1.0, 1), (2, "A", "ask", 0.5, 1), (3, "A", "bid", 2.0, 1)])
    assert both(find, data, "book_l2") == ([], [])


def test_the_same_time_in_two_symbols_is_two_books(find: Finder) -> None:
    data = book(
        [
            (1, "A", "bid", 1.0, 1),
            (1, "B", "bid", 5.0, 1),
            (1, "A", "ask", 1.1, 1),
            (1, "B", "ask", 5.0, 1),
        ]
    )
    assert both(find, data, "book_l2") == ([], [(1, 5.0, 5.0)])


@pytest.mark.parametrize("side", [None, "middle"])
def test_a_level_without_a_side_is_not_judged(find: Finder, side: str | None) -> None:
    data = book([(1, "A", side, 9.0, 1), (1, "A", "bid", 2.0, 1), (1, "A", "ask", 1.0, 1)])
    assert both(find, data, "book_l2") == ([(1, 2.0, 1.0)], [])


def test_book_messages() -> None:
    crossed = {"row": 0, "symbol": "A", "ts_ns": 0, "bid": 1.2, "ask": 1.1}
    assert get_check("crossed_book").describe(crossed) == "bid 1.2 is above ask 1.1"
    locked = crossed | {"bid": 1.1}
    assert get_check("locked_book").describe(locked) == "bid and ask are both 1.1"
