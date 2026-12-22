"""The shared messy data contains every error the planned checks look for.

The rules are written here once more, in plain Polars and without the checks. A check that can't
find anything in the shared data makes the parity suite fail, so a gap has to show up here first.
"""

from collections.abc import Callable
from typing import Final

import polars as pl
import pytest
from conftest import MESSY, SECOND

from tickcheck.config import CalendarSessions
from tickcheck.model import KINDS, Kind
from tickcheck.sessions import SessionTable

Count = Callable[[pl.DataFrame], int]
TICKS: Final[tuple[Kind, ...]] = ("trades", "quotes", "book_l2")
ts = pl.col("ts")


def rows_where(rule: pl.Expr) -> Count:
    return lambda data: data.filter(rule).height


def previous(column: str, *by: str) -> pl.Expr:
    return pl.col(column).shift(1).over("symbol", *by)


def best(data: pl.DataFrame) -> pl.DataFrame:
    """The best bid and ask of each quote or snapshot."""
    if "bid" in data.columns:
        return data.select("bid", "ask")
    level = data.filter(pl.col("size") > 0, ts.is_not_null())
    price = pl.col("price").fill_nan(None)
    return level.group_by("symbol", "ts").agg(
        bid=price.filter(pl.col("side") == "bid").max(),
        ask=price.filter(pl.col("side") == "ask").min(),
    )


def with_sessions(data: pl.DataFrame) -> pl.DataFrame:
    times = data.filter(ts.is_not_null()).with_columns(ts_ns=ts)
    if times.is_empty():
        return times.with_columns(open_ns=ts, close_ns=ts, open_time_ns=ts)
    first, last = times["ts"].sort().gather([0, -1])
    sessions = SessionTable.build(CalendarSessions(calendar="XNYS"), first, last)
    return sessions.join_polars(times.lazy()).collect()


def copies(data: pl.DataFrame) -> int:
    known = data.filter(ts.is_not_null())
    return known.height - known.unique().height


def gaps(data: pl.DataFrame) -> int:
    known = data.filter(pl.col("seq").is_not_null())
    return known.filter(pl.col("seq") > previous("seq", "channel") + 1).height


def long_silences(data: pl.DataFrame) -> int:
    """More than ten minutes of open market without a quote."""
    waited = pl.col("open_time_ns").diff().over("symbol")
    return with_sessions(data).filter(waited > 600 * SECOND).height


def outside(data: pl.DataFrame) -> int:
    late = pl.col("open_ns").is_null() | (ts >= pl.col("close_ns"))
    return with_sessions(data).filter(late).height


def absent_bars(data: pl.DataFrame) -> int:
    """Holes inside a day, in bars of one minute."""
    known = data.filter(ts.is_not_null()).sort("symbol", "ts")
    step = ts.diff().over("symbol")
    return known.filter(step > 60 * SECOND, step < 3_600 * SECOND).height


def only_whole_seconds(data: pl.DataFrame) -> int:
    known = data["ts"].drop_nulls()
    plausible = len(known) > 0 and known.min() > 10**18  # type: ignore[operator]
    return int(plausible and len(known) > 1 and (known % SECOND == 0).all())


PRICES = {
    "trades": ["price", "size"],
    "quotes": ["bid", "bid_size", "ask", "ask_size"],
    "book_l2": ["price"],  # A size of 0 is an empty level.
    "bars": ["open", "high", "low", "close"],
}
ERRORS: Final[dict[str, tuple[tuple[Kind, ...], Callable[[Kind], Count]]]] = {
    "nonpositive_values": (
        KINDS,
        lambda kind: rows_where(pl.any_horizontal(pl.col(c) <= 0 for c in PRICES[kind])),
    ),
    "nonpositive_values, size in a book": (("book_l2",), lambda _: rows_where(pl.col("size") < 0)),
    "monotonic_timestamps": (KINDS, lambda _: rows_where(ts < previous("ts"))),
    "monotonic_timestamps, strict": (KINDS, lambda _: rows_where(ts == previous("ts"))),
    "duplicate_rows": (KINDS, lambda _: copies),
    "sequence_gaps": (TICKS, lambda _: gaps),
    "crossed_book": (
        ("quotes", "book_l2"),
        lambda _: lambda data: rows_where(pl.col("bid") > pl.col("ask"))(best(data)),
    ),
    "locked_book": (
        ("quotes", "book_l2"),
        lambda _: lambda data: rows_where(pl.col("bid") == pl.col("ask"))(best(data)),
    ),
    "stale_quotes": (("quotes",), lambda _: long_silences),
    "outlier_prints": (
        ("trades",),
        lambda _: rows_where(pl.col("price") > 5 * pl.col("price").median().over("symbol")),
    ),
    "out_of_session": (("trades",), lambda _: outside),
    "ohlc_consistency, prices": (
        ("bars",),
        lambda _: rows_where(
            (pl.col("low") > pl.min_horizontal("open", "close"))
            | (pl.col("high") < pl.max_horizontal("open", "close"))
        ),
    ),
    "ohlc_consistency, volume": (("bars",), lambda _: rows_where(pl.col("volume") < 0)),
    "missing_bars": (("bars",), lambda _: absent_bars),
    "price_jump": (
        ("bars",),
        lambda _: rows_where((pl.col("close") / previous("close")).log().abs() > 0.5),
    ),
    "timestamp_resolution, wrong unit": (KINDS, lambda _: rows_where(ts < 10**17)),
    "timestamp_resolution, too coarse": (KINDS, lambda _: only_whole_seconds),
}
PAIRS = [(name, kind) for name, (kinds, _) in ERRORS.items() for kind in kinds]


@pytest.mark.parametrize(("name", "kind"), PAIRS)
def test_the_shared_data_has_every_error(name: str, kind: Kind) -> None:
    count = ERRORS[name][1](kind)
    frames = [frame.fill_nan(None) for (k, _), frame in MESSY.items() if k == kind]
    assert sum(count(frame) for frame in frames) > 0


def test_some_trades_are_shortly_before_the_open() -> None:
    """Not only times in the wrong unit, which are outside any session."""
    assert 0 < outside(MESSY["trades", "messy"]) < 300


def test_every_planned_check_is_here() -> None:
    assert len({name.split(",")[0] for name in ERRORS}) == 13
