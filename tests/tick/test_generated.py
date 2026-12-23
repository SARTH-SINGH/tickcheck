"""Every check against its rule in plain Python, on small generated tables.

The rule is worked out for a table, and the library then runs on a changed one: with rows of other
symbols in between, with more rows at the end, at another time, or with other prices. What it finds
must have changed in the same way and no other. Both engines must agree exactly, as always.
"""

import math
import statistics
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import polars as pl
import pytest
from conftest import find_on_both
from hypothesis import given, settings
from hypothesis import strategies as st

from tickcheck.checks import registry
from tickcheck.model import COLUMNS, KINDS, Kind

Row = dict[str, Any]
Rule = Callable[[list[Row], dict[str, Any], Kind], Iterator[Row]]

SECOND = 10**9
HOUR = 3600 * SECOND
DAY = 24 * HOUR
FRIDAY = int(datetime(2026, 3, 6, tzinfo=UTC).timestamp()) * SECOND
TICKS: tuple[Kind, ...] = ("trades", "quotes", "book_l2")
PRICES = {"price", "bid", "ask", "open", "high", "low", "close"}


# ---------------------------------------------------------------- the rules


def known(rows: list[Row], *columns: str) -> list[Row]:
    return [row for row in rows if all(row[column] is not None for column in columns)]


def with_previous(rows: Iterable[Row], *by: str) -> Iterator[tuple[Row, Row]]:
    """Each row and the one before it with the same values in `by`."""
    last: dict[tuple[Any, ...], Row] = {}
    for row in rows:
        key = tuple(row[column] for column in by)
        if key in last:
            yield last[key], row
        last[key] = row


def monotonic(rows: list[Row], params: dict[str, Any], _: Kind) -> Iterator[Row]:
    for before, row in with_previous(known(rows, "ts", "symbol"), "symbol"):
        if row["ts"] < before["ts"] or (params["strict"] and row["ts"] == before["ts"]):
            yield row | {"previous_ts_ns": before["ts"]}


def duplicates(rows: list[Row], params: dict[str, Any], kind: Kind) -> Iterator[Row]:
    key = params.get("key") or ["ts", "symbol", *COLUMNS[kind]]
    first: dict[tuple[Any, ...], int] = {}
    for row in rows:
        values = tuple(row[column] for column in key)
        if any(value is not None for value in values):
            seen = first.setdefault((row["symbol"], *values), row["row"])
            if seen != row["row"]:
                yield row | {"first_row": seen}


def gaps(rows: list[Row], _: dict[str, Any], __: Kind) -> Iterator[Row]:
    for before, row in with_previous(known(rows, "seq", "symbol"), "symbol", "channel"):
        if row["seq"] - before["seq"] > 1:
            yield row | {"expected": before["seq"] + 1, "received": row["seq"]}


def best_prices(rows: list[Row], kind: Kind) -> Iterator[Row]:
    if kind == "quotes":
        for row in known(rows, "bid", "ask"):
            if all(row[size] is None or row[size] > 0 for size in ("bid_size", "ask_size")):
                yield row
        return
    books = defaultdict(list)
    for row in known(rows, "ts", "symbol", "side", "price", "size"):
        books[row["symbol"], row["ts"]].append(row)
    for book in books.values():
        bids, asks = (
            [row["price"] for row in book if row["side"] == side and row["size"] > 0]
            for side in ("bid", "ask")
        )
        if bids and asks:
            yield book[0] | {"bid": max(bids), "ask": min(asks)}


def crossed(rows: list[Row], _: dict[str, Any], kind: Kind) -> Iterator[Row]:
    return (row for row in best_prices(rows, kind) if row["bid"] > row["ask"])


def locked(rows: list[Row], _: dict[str, Any], kind: Kind) -> Iterator[Row]:
    return (row for row in best_prices(rows, kind) if row["bid"] == row["ask"])


def stale(rows: list[Row], params: dict[str, Any], _: Kind) -> Iterator[Row]:
    rows = known(rows, "ts", "symbol")
    for before, row in with_previous(rows, "symbol"):
        if row["ts"] - before["ts"] > 60 * SECOND:
            yield row | {"gap_ns": row["ts"] - before["ts"], "at_end": False}
    if "end" in params:
        end = int(datetime.fromisoformat(params["end"]).timestamp()) * SECOND
        for row in {row["symbol"]: row for row in rows}.values():
            if end - row["ts"] > 60 * SECOND:
                yield row | {"gap_ns": end - row["ts"], "at_end": True}


def resolution(rows: list[Row], params: dict[str, Any], _: Kind) -> Iterator[Row]:
    first, last = (int(datetime(year, 1, 1, tzinfo=UTC).timestamp()) for year in (1971, 2100))
    units = {"ns": 1, "us": 10**3, "ms": 10**6, "s": SECOND, "d": DAY}
    plausible = []
    for row in known(rows, "ts"):
        fits = [u for u, n in units.items() if first * SECOND <= row["ts"] * n <= last * SECOND]
        if "ns" in fits:
            plausible.append(row)
        else:
            yield row | {"likely_unit": fits[0] if fits else None, "actual_unit": None}
    if plausible and "expected_unit" in params:
        for unit in ("d", "s"):  # Those longer than the ms that is expected
            if all(row["ts"] % units[unit] == 0 for row in plausible):
                yield plausible[0] | {"likely_unit": None, "actual_unit": unit}
                return


def outliers(rows: list[Row], params: dict[str, Any], _: Kind) -> Iterator[Row]:
    past = defaultdict(list)
    for row in known(rows, "price", "symbol"):
        window = past[row["symbol"]][-params["window"] :]
        past[row["symbol"]].append(row["price"])
        if len(window) >= params["min_trades"]:
            median = statistics.median(window)
            mad = statistics.median(abs(price - median) for price in window)
            allowed = params["k"] * 1.4826 * max(mad, params["floor"] * abs(median))
            if abs(row["price"] - median) > allowed:
                yield row | {"median": median, "allowed": allowed}


def nonpositive(rows: list[Row], _: dict[str, Any], kind: Kind) -> Iterator[Row]:
    columns = [name for name, dtype in COLUMNS[kind].items() if dtype == pl.Float64]
    for row in rows:
        for name in columns:
            may_be_zero = kind == "book_l2" and name == "size"
            value = row[name]
            if name == "volume" or value is None or value > 0 or (value == 0 and may_be_zero):
                continue
            yield row | {"column": name, "value": value}
            break


def candles(rows: list[Row], _: dict[str, Any], __: Kind) -> Iterator[Row]:
    pairs = [("low", "high"), ("low", "open"), ("low", "close"), ("open", "high")]
    for row in rows:
        broken = [
            f"{a} <= {b}"
            for a, b in [*pairs, ("close", "high")]
            if row[a] is not None and row[b] is not None and row[a] > row[b]
        ]
        if row["volume"] is not None and row["volume"] < 0:
            broken.append("volume >= 0")
        if broken:
            yield row | {"rules": ", ".join(broken)}


def jumps(rows: list[Row], params: dict[str, Any], _: Kind) -> Iterator[Row]:
    for before, row in with_previous(known(rows, "close", "symbol"), "symbol"):
        if min(before["close"], row["close"]) > 0:
            move = math.log(row["close"] / before["close"])
            if abs(move) > params["threshold"]:
                yield row | {"previous_close": before["close"]}


def closed(rows: list[Row], params: dict[str, Any], _: Kind) -> Iterator[Row]:
    """The market is open from 09:00 to 17:00 UTC, Monday to Friday."""
    for row in known(rows, "ts"):
        day, time = divmod(row["ts"], DAY)
        weekday = (day + 3) % 7 < 5  # 1 January 1970 was a Thursday.
        late = time > 17 * HOUR or (time == 17 * HOUR and not params["include_close"])
        if not weekday or time < 9 * HOUR or late:
            yield row


def holes(rows: list[Row], _: dict[str, Any], __: Kind) -> Iterator[Row]:
    """Bars of one hour, in a market that never closes."""
    in_order = sorted(known(rows, "ts", "symbol"), key=lambda row: row["ts"])
    for before, row in with_previous(in_order, "symbol"):
        expected = before["ts"] // HOUR + 1
        if row["ts"] // HOUR > expected:
            missing = {"missing": row["ts"] // HOUR - expected, "interval_ns": HOUR}
            hole = {"row": None, "ts": expected * HOUR, "next_ts_ns": row["ts"]}
            yield row | missing | hole


# ---------------------------------------------------------------- what may change


TWO_TIMES = st.sampled_from([FRIDAY, FRIDAY + SECOND])  # Few, so that snapshots have several rows
CLOSE_TOGETHER = st.integers(0, 6).map(lambda n: FRIDAY + n * 30 * SECOND)


@dataclass(frozen=True)
class Case:
    """How to try one check."""

    rule: Rule
    kinds: tuple[Kind, ...]
    params: st.SearchStrategy[dict[str, Any]] = field(default_factory=lambda: st.just({}))
    sessions: Any = None
    times: st.SearchStrategy[int] = CLOSE_TOGETHER
    later: bool = True
    """Rows at the end change nothing about the rows before them."""
    shift: int | None = SECOND
    """Moving all times by any number of these moves the findings and changes nothing else."""
    scale: bool = True
    """So does making all prices larger or smaller."""
    add: bool = True
    """So does adding the same to all prices."""
    left_out: tuple[str, ...] = ()
    """Fields the rule here doesn't work out."""


def params(**choices: st.SearchStrategy[Any]) -> st.SearchStrategy[dict[str, Any]]:
    return st.fixed_dictionaries(choices)


LIMITS = st.sampled_from([31_536_000 * SECOND, 4_102_444_800 * SECOND])  # Starts of 1971 and 2100
SOME_UNITS = st.sampled_from([1, 10**3, 10**6, SECOND, DAY])
CASES = {
    "monotonic_timestamps": Case(monotonic, KINDS, params(strict=st.booleans())),
    "duplicate_rows": Case(
        duplicates,
        KINDS,
        st.sampled_from([{}, {"key": ["ts"]}, {"key": ["symbol", "ts"]}]),
    ),
    "sequence_gaps": Case(gaps, TICKS),
    "crossed_book": Case(crossed, ("quotes",)),
    "crossed_book, snapshots": Case(crossed, ("book_l2",), times=TWO_TIMES, later=False),
    "locked_book": Case(locked, ("quotes",)),
    "locked_book, snapshots": Case(locked, ("book_l2",), times=TWO_TIMES, later=False),
    "stale_quotes": Case(stale, ("quotes",)),
    "stale_quotes, end": Case(
        stale, ("quotes",), st.just({"end": "2026-03-06T00:02:30Z"}), later=False, shift=None
    ),
    "timestamp_resolution": Case(
        resolution,
        KINDS,
        times=st.builds(lambda n, unit: (FRIDAY + n * DAY) // unit, st.integers(-1, 1), SOME_UNITS)
        | st.builds(lambda end, unit, n: end // unit + n, LIMITS, SOME_UNITS, st.integers(-1, 1))
        | st.sampled_from([0, -1, 2**62, 2**63 - 1, -(2**63)]),
        shift=None,
    ),
    "timestamp_resolution, coarse": Case(
        resolution,
        KINDS,
        st.just({"expected_unit": "ms"}),
        times=st.sampled_from([FRIDAY, FRIDAY + DAY, FRIDAY + SECOND, FRIDAY + 10**6, 5]),
        later=False,
        shift=None,
    ),
    "outlier_prints": Case(
        outliers,
        ("trades",),
        params(
            window=st.integers(2, 6),
            min_trades=st.integers(1, 2),
            k=st.sampled_from([0.5, 1.0, 1 / 1.4826]),
            floor=st.sampled_from([0.0, 0.1]),
        ),
        add=False,
    ),
    "nonpositive_values": Case(nonpositive, KINDS, add=False),
    "ohlc_consistency": Case(candles, ("bars",)),
    "price_jump": Case(
        jumps,
        ("bars",),
        params(threshold=st.sampled_from([0.2, math.log(2), math.log(1.5)])),
        add=False,
        left_out=("split",),
    ),
    "out_of_session": Case(
        closed,
        ("trades",),
        params(include_close=st.booleans()),
        sessions={"timezone": "UTC", "hours": "09:00-17:00"},
        times=st.builds(
            lambda day, hour, ns: FRIDAY + day * DAY + hour * HOUR + ns,
            st.integers(0, 3),
            st.sampled_from([0, 9, 12, 17]),
            st.integers(-1, 1),
        ),
        shift=7 * DAY,
        left_out=("close_ns",),
    ),
    "missing_bars": Case(
        holes,
        ("bars",),
        st.just({"interval": "1h"}),
        sessions="24/7",
        times=st.builds(
            lambda hour, ns: FRIDAY + hour * HOUR + ns, st.integers(0, 60), st.sampled_from([0, 1])
        ),
        later=False,
        shift=DAY,
    ),
}


def test_every_check_is_here() -> None:
    assert {name.split(",")[0] for name in CASES} == set(registry())


def tables(case: Case, kind: Kind, symbols: list[str | None], most: int) -> Any:
    """Small tables in which values repeat, tie and go missing. Prices are quarters, which floats
    hold exactly."""
    quarters = st.sampled_from([4, 4, 5, 6, 8, 32, 0, -4, None])
    sizes = st.sampled_from([1.0, 1.0, 2.0, 0.0, -1.0, None])
    values: dict[pl.DataType, Any] = {
        pl.Float64(): sizes,
        pl.Int64(): st.sampled_from([1, 2, 3, 5, 2**53 + 1, 2**53 + 3, None]),
        pl.String(): st.sampled_from(["x", None]),
    }
    columns = {name: values[dtype] for name, dtype in COLUMNS[kind].items()}
    prices = quarters.map(lambda n: None if n is None else n / 4)
    columns |= {name: prices for name in columns if name in PRICES}
    ts = st.one_of(case.times, case.times, case.times, st.none())
    if kind == "book_l2":
        # A level needs all its values and a book several levels, so little may be missing.
        symbols = symbols[:1] * 4 + symbols
        ts = st.one_of(*[case.times] * 9, st.none())
        columns["side"] = st.sampled_from([*["bid", "ask"] * 5, None])
        columns["price"] = st.sampled_from([1.0, 1.25, 1.5] * 4 + [None])
        columns["size"] = st.sampled_from([1.0, 0.0] * 5 + [-1.0, None])
        most *= 2
    row = st.fixed_dictionaries({"ts": ts, "symbol": st.sampled_from(symbols), **columns})
    # Every length is equally likely. Otherwise most tables have only a few rows.
    return st.integers(0, most).flatmap(lambda n: st.lists(row, min_size=n, max_size=n))


def number(rows: list[Row]) -> list[Row]:
    return [row | {"row": at} for at, row in enumerate(rows)]


@pytest.mark.parametrize("name", CASES)
@settings(max_examples=500, deadline=None)
@given(data=st.data())
def test_a_check_follows_its_rule_and_nothing_else(name: str, data: st.DataObject) -> None:
    case = CASES[name]
    check = registry()[name.split(",")[0]]
    kind = data.draw(st.sampled_from(case.kinds))
    chosen = data.draw(case.params)
    rows = data.draw(tables(case, kind, ["A", "A", "B", None], 14))
    expected = [
        {column: row[column] for column in ("row", "symbol", "ts")}
        | {column: row[column] for column in check.fields if column not in case.left_out}
        for row in case.rule(number(rows), chosen, kind)
    ]
    money = {"value", "median", "allowed", "previous_close", *PRICES} & set(check.fields)

    changes = ["nothing"] + ["others"] * ("coarse" not in name)
    changes += ["later"] * case.later + ["scale"] * case.scale + ["add"] * case.add
    change = data.draw(st.sampled_from(changes + ["shift"] * (case.shift is not None)))
    judged = None
    if change == "others":
        places = data.draw(st.lists(st.booleans(), min_size=len(rows), max_size=len(rows)))
        others = iter(data.draw(tables(case, kind, ["C", "D"], 14)))
        mixed: list[Row] = []
        moved: dict[int | None, int | None] = {None: None}
        for at, (row, other) in enumerate(zip(rows, places, strict=True)):
            mixed += [new for new in [next(others, None)] if other and new is not None]
            moved[at] = len(mixed)
            mixed.append(row)
        rows = [*mixed, *others]
        numbers = [column for column in ("row", "first_row") if column in ("row", *check.fields)]
        expected = [row | {column: moved[row[column]] for column in numbers} for row in expected]
    elif change == "later":
        judged = len(rows)
        rows = rows + data.draw(tables(case, kind, ["A", "B", None], 6))
    elif change == "shift":
        assert case.shift is not None
        by = case.shift * data.draw(st.integers(-50, 50))
        columns = {"ts", "previous_ts_ns", "next_ts_ns"}
        rows, expected = moved_by(rows, columns, by), moved_by(expected, columns, by)
    elif change == "add":
        by = data.draw(st.integers(-40, 40)) / 4
        rows, expected = moved_by(rows, PRICES, by), moved_by(expected, money, by)
    elif change == "scale":
        # By a power of two, so that nothing is rounded, up to the largest floats there are
        factor = 2.0 ** data.draw(st.sampled_from([-1000, -3, 1, 7, 1020]))
        rows = times(rows, PRICES, factor)
        if name == "nonpositive_values":  # A size keeps its value.
            expected = [
                times([row], {"value"}, factor)[0] if row["column"] in PRICES else row
                for row in expected
            ]
        else:
            expected = times(expected, money, factor)

    schema = {"ts": pl.Int64, "symbol": pl.String, **COLUMNS[kind]}
    frame = pl.DataFrame(rows, schema=schema)
    got = find_on_both(check.name, frame, kind, case.sessions, chosen).violations
    found = got.rename({"ts_ns": "ts"}).drop(case.left_out).to_dicts()
    if judged is not None:
        found = [row for row in found if row["row"] < judged]
    if change == "others":
        found = [row for row in found if row["symbol"] not in ("C", "D")]
    assert sorted(found, key=repr) == sorted(expected, key=repr)


def moved_by(rows: list[Row], columns: set[str], by: float) -> list[Row]:
    return [
        row | {name: row[name] + by for name in columns & set(row) if row[name] is not None}
        for row in rows
    ]


def times(rows: list[Row], columns: set[str], factor: float) -> list[Row]:
    return [
        row | {name: row[name] * factor for name in columns & set(row) if row[name] is not None}
        for row in rows
    ]
