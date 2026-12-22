"""Data without errors: uneven gaps, prices in ticks, several symbols, real New York hours."""

from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta
from functools import cache
from typing import Any, Final, TypeAlias
from zoneinfo import ZoneInfo

import numpy as np
import numpy.typing as npt
import polars as pl

from tickcheck.model import COLUMNS, Kind

LEVELS: Final = 5
"""Price levels on each side of a book snapshot."""

SECOND: Final = 10**9
MINUTE: Final = 60 * SECOND
TICK: Final = 100
"""Prices are whole cents."""

# What clean data never goes beyond, so that a check with higher limits stays silent on it.
# Tests hold the data to these.
MAX_GAP_NS: Final = 3 * SECOND
"""Open market time between two events of a symbol."""
MAX_TRADE_SPREADS: Final = 10
"""A trade's distance from the median of the 50 before it, in units of 1.4826 x their MAD."""
MAX_TRADE_MOVE: Final = 0.002
"""The same distance as a share of the median. The only limit where the MAD is 0, as it can be."""
MAX_BAR_MOVE: Final = 0.003
"""The logarithm of a bar's close divided by the close before it."""

Ints: TypeAlias = npt.NDArray[np.int64]
Columns: TypeAlias = dict[str, Any]

# Written out here, although the library knows calendars, because it is what the library's
# session checks are measured against.
_FIRST_DAY = date(2026, 3, 2)
_LAST_DAY = date(2026, 12, 31)
_HOLIDAYS = frozenset(
    {
        date(2026, 4, 3),
        date(2026, 5, 25),
        date(2026, 6, 19),
        date(2026, 7, 3),
        date(2026, 9, 7),
        date(2026, 11, 26),
        date(2026, 12, 25),
    }
)
_HALF_DAYS = frozenset({date(2026, 11, 27), date(2026, 12, 24)})


@cache
def trading_hours() -> tuple[tuple[int, int], ...]:
    """Open and close of every New York session from March to December 2026, in nanoseconds."""
    zone = ZoneInfo("America/New_York")
    hours = []
    day = _FIRST_DAY
    while day <= _LAST_DAY:
        if day.weekday() < 5 and day not in _HOLIDAYS:
            closes = time(13) if day in _HALF_DAYS else time(16)
            ends = (datetime.combine(day, at, zone) for at in (time(9, 30), closes))
            opened, closed = (int(end.timestamp()) * SECOND for end in ends)
            hours.append((opened, closed))
        day += timedelta(days=1)
    return tuple(hours)


def clean(kind: Kind, rows: int, rng: np.random.Generator) -> pl.DataFrame:
    """About `rows` rows, in the order a feed would send them."""
    if rows < 1:
        raise ValueError("rows must be at least 1")
    parts = _MAKERS[kind](rows, rng)
    frame = pl.concat([pl.DataFrame(columns) for columns in parts])
    if kind == "trades":
        frame = frame.sort("ts", maintain_order=True)
        first = int(rng.integers(10**6, 10**7))
        frame = frame.with_columns(trade_id=pl.int_range(first, first + pl.len()).cast(pl.String))
    else:
        frame = frame.sort("ts", maintain_order=True)
    if kind == "bars":
        frame = frame.head(rows)
    schema = {"ts": pl.Datetime("ns", "UTC"), "symbol": pl.String(), **COLUMNS[kind]}
    return frame.select(pl.col(name).cast(dtype) for name, dtype in schema.items())


def _symbols(rows: int, usual: int, most_rows: int) -> list[str]:
    """Few when there is little data, and more when one symbol's year would be too short."""
    count = max(min(usual, max(1, rows // 200)), -(-rows // most_rows))
    return [f"SYM{at:02d}" for at in range(count)]


def _split(rows: int, symbols: list[str]) -> list[tuple[str, int]]:
    size, extra = divmod(rows, len(symbols))
    return [(name, size + (at < extra)) for at, name in enumerate(symbols) if size + (at < extra)]


def _event_times(count: int, mean_gap: float, rng: np.random.Generator) -> Ints:
    """Uneven times inside trading hours, never more than 3 seconds of open market apart."""
    gaps = np.minimum(rng.exponential(mean_gap, count), 2.9) * SECOND
    open_time = np.cumsum(gaps.astype(np.int64) + rng.integers(1_000, 1_000_000, count))
    hours = np.array(trading_hours(), dtype=np.int64)
    ends = np.cumsum(hours[:, 1] - hours[:, 0])
    session = np.searchsorted(ends, open_time, side="right")
    times: Ints = hours[session, 1] - (ends[session] - open_time)
    return times


def _middle(count: int, step: float, rng: np.random.Generator) -> npt.NDArray[np.float64]:
    """A random walk in ticks, starting between 50 and 500 dollars."""
    walk = rng.integers(50 * TICK, 500 * TICK) + np.cumsum(rng.normal(0, step, count))
    return np.maximum(walk, 10 * TICK)


def _numbered(channels: Ints, rng: np.random.Generator) -> Ints:
    """Sequence numbers that count up by one in each channel."""
    seq = np.empty(len(channels), dtype=np.int64)
    for channel in np.unique(channels):
        mine = channels == channel
        seq[mine] = np.arange(mine.sum()) + rng.integers(1, 10**6)
    return seq


def _sizes(count: int, rng: np.random.Generator) -> npt.NDArray[np.float64]:
    return rng.geometric(0.02, count).astype(np.float64)


def _trades(rows: int, rng: np.random.Generator) -> list[Columns]:
    parts = []
    for symbol, count in _split(rows, _symbols(rows, 5, 3_000_000)):
        channels = rng.integers(0, 2, count)
        # Trades bounce between the bid and the ask around a slowly moving middle.
        ticks = np.rint(_middle(count, 0.3, rng)) + rng.integers(-2, 3, count)
        parts.append(
            {
                "ts": _event_times(count, 0.9, rng),
                "symbol": [symbol] * count,
                "price": ticks / TICK,
                "size": _sizes(count, rng),
                "side": np.array(["buy", "sell"])[rng.integers(0, 2, count)],
                "seq": _numbered(channels, rng),
                "channel": np.array(["A", "B"])[channels],
            }
        )
    return parts


def _quotes(rows: int, rng: np.random.Generator) -> list[Columns]:
    parts = []
    for symbol, count in _split(rows, _symbols(rows, 5, 3_000_000)):
        channels = rng.integers(0, 2, count)
        middle = np.rint(_middle(count, 0.3, rng))
        parts.append(
            {
                "ts": _event_times(count, 0.5, rng),
                "symbol": [symbol] * count,
                "bid": (middle - rng.integers(1, 3, count)) / TICK,
                "bid_size": _sizes(count, rng),
                "ask": (middle + rng.integers(1, 3, count)) / TICK,
                "ask_size": _sizes(count, rng),
                "seq": _numbered(channels, rng),
                "channel": np.array(["A", "B"])[channels],
            }
        )
    return parts


def _books(rows: int, rng: np.random.Generator) -> list[Columns]:
    each = 2 * LEVELS
    parts = []
    snapshots = max(1, rows // each)
    for symbol, count in _split(snapshots, _symbols(rows, 5, 3_000_000)):
        middle = np.rint(_middle(count, 0.3, rng))
        away = np.arange(1, LEVELS + 1)
        bids = middle[:, None] - away
        asks = middle[:, None] + away
        parts.append(
            {
                "ts": np.repeat(_event_times(count, 0.9, rng), each),
                "symbol": [symbol] * (count * each),
                "side": np.tile(np.repeat(np.array(["bid", "ask"]), LEVELS), count),
                "price": np.hstack([bids, asks]).ravel() / TICK,
                "size": _sizes(count * each, rng),
                "seq": np.repeat(np.arange(count) + rng.integers(1, 10**6), each),
                "channel": ["A"] * (count * each),
            }
        )
    return parts


def _bars(rows: int, rng: np.random.Generator) -> list[Columns]:
    symbols = _symbols(rows, 20, 60_000)
    count = -(-rows // len(symbols))
    grid = np.concatenate([np.arange(o, c, MINUTE, dtype=np.int64) for o, c in trading_hours()])
    parts = []
    for symbol in symbols:
        # One price more than bars: each bar opens at the close before it.
        walk = np.exp(np.cumsum(rng.normal(0, 0.0004, count + 1)))
        ticks = np.maximum(np.rint(rng.integers(50 * TICK, 500 * TICK) * walk), 10 * TICK)
        opened, closed = ticks[:-1], ticks[1:]
        parts.append(
            {
                "ts": grid[:count],
                "symbol": [symbol] * count,
                "open": opened / TICK,
                "high": (np.maximum(opened, closed) + rng.integers(0, 4, count)) / TICK,
                "low": (np.minimum(opened, closed) - rng.integers(0, 4, count)) / TICK,
                "close": closed / TICK,
                "volume": _sizes(count, rng) * 100,
            }
        )
    return parts


_MAKERS: Final[Mapping[Kind, Callable[[int, np.random.Generator], list[Columns]]]] = {
    "trades": _trades,
    "quotes": _quotes,
    "book_l2": _books,
    "bars": _bars,
}
