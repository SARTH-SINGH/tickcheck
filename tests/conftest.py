"""Data that goes wrong in every way the library knows, and a helper that tries both engines."""

import random
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

import polars as pl
import pytest

from tickcheck import checks
from tickcheck.config import load_config
from tickcheck.model import COLUMNS, KINDS, Kind
from tickcheck.normalize import Data
from tickcheck.runner import Found, open_data, plan_check

# The tests are about the checks of the library, whatever plugins are installed next to it.
checks.entry_points = lambda **_: ()  # type: ignore[assignment]

SECOND = 10**9
FRIDAY_OPEN = int(datetime(2026, 3, 6, 14, 30, tzinfo=UTC).timestamp()) * SECOND
"""New York's open on the last trading day before the clocks change."""


class Finder(Protocol):
    def __call__(
        self, check: str, data: Data, kind: Kind = ..., sessions: Any = ..., **params: Any
    ) -> list[dict[str, Any]]: ...


@pytest.fixture
def find() -> Finder:
    """Run one check on both engines, compare exactly, and return the violations as dicts.

    Whole-number times are nanoseconds.
    """

    def run(
        check: str, data: Data, kind: Kind = "trades", sessions: Any = None, **params: Any
    ) -> list[dict[str, Any]]:
        return find_on_both(check, data, kind, sessions, params).violations.to_dicts()

    return run


def find_on_both(
    name: str, data: Data, kind: Kind, sessions: Any, params: dict[str, Any], ts_unit: str = "ns"
) -> Found:
    """What a check finds, after checking that both engines find exactly the same."""
    config = load_config({"kind": kind, "ts_unit": ts_unit, "sessions": sessions})
    check, planned = plan_check(name, params, kind)
    found = []
    for backend in ("polars", "duckdb"):
        with open_data(data, config, backend) as opened:  # type: ignore[arg-type]
            opened.refuse_problems(check, planned)
            found.append(opened.find(check, planned))
    left, right = found
    assert left.rows_checked == right.rows_checked
    assert left.violations.schema == right.violations.schema
    assert left.violations.equals(right.violations), f"\n{left.violations}\n{right.violations}"
    return left


# ---------------------------------------------------------------- messy data


def _ticks(kind: Kind, seed: int, rows: int) -> pl.DataFrame:
    """Two busy symbols, one with a single row, one null, over a weekend and a clock change."""
    rng = random.Random(seed)
    price = {"AAA": 100.0, "BBB": 5.0}
    seq = {"AAA": 1, "BBB": 500}
    ts = FRIDAY_OPEN
    out: list[dict[str, Any]] = []
    for at in range(rows):
        roll = rng.random()
        if at == rows // 2:
            # Monday, five minutes before the open, which is an hour earlier in UTC by then
            ts = FRIDAY_OPEN + (3 * 86_400 - 3_900) * SECOND
        ts += rng.choice([0, 1, 10**6, SECOND, 5 * SECOND]) + (roll < 0.01) * 900 * SECOND
        symbol = rng.choice(["AAA", "BBB"])
        price[symbol] = round(price[symbol] * (1 + rng.gauss(0, 0.0003)), 4)
        seq[symbol] += rng.choices([1, 0, 3, -2], [94, 2, 2, 2])[0]
        mid = price[symbol] * (10 if 0.01 < roll < 0.02 else 1)
        row: dict[str, Any] = {
            "ts": ts - (60 * SECOND if 0.02 < roll < 0.03 else 0),
            "symbol": symbol,
            "seq": None if 0.03 < roll < 0.04 else seq[symbol],
            "channel": rng.choice(["x", "x", "y", None]),
        }
        bad = rng.choices([None, 0.0, -1.0, float("nan"), "ok"], [1, 1, 1, 1, 96], k=4)
        size = [float(rng.randint(1, 50)) if b == "ok" else b for b in bad]
        if kind == "trades":
            row |= {"price": mid if bad[3] == "ok" else bad[3], "size": size[0]}
            row |= {"side": rng.choice(["buy", "sell", None]), "trade_id": str(at)}
        elif kind == "quotes":
            gap = rng.choices([0.01, 0.0, -0.01], [90, 5, 5])[0]
            row |= {"bid": mid, "bid_size": size[0], "ask": mid + gap, "ask_size": size[1]}
        else:
            for side, step in (("bid", -1), ("bid", -2), ("ask", 1), ("ask", 2)):
                shift = rng.choices([step, 0, -step], [90, 5, 5])[0] * 0.01
                level = {"side": side, "price": mid + shift, "size": rng.choice([*size, 0.0])}
                out.append({**row, **level})
            if bad[3] != "ok":
                out[-1]["price"] = bad[3]
        if kind != "book_l2":
            out.append(row)
        if 0.04 < roll < 0.06:
            out.append(dict(out[rng.randrange(len(out))]))  # An exact copy of an earlier row
    out.append({**out[0], "symbol": "ONE"})
    out.append({**out[1], "symbol": None})
    out.insert(3, {**out[2], "ts": None})
    return pl.DataFrame(out, schema={"ts": pl.Int64, "symbol": pl.String, **COLUMNS[kind]})


def _bars(seed: int, rows: int, step: int) -> pl.DataFrame:
    """Bars every `step`, with some missing, some impossible and a halving like a split."""
    rng = random.Random(seed)
    out: list[dict[str, Any]] = []
    for symbol, price in (("AAA", 100.0), ("BBB", 5.0)):
        last = price
        for at in range(rows):
            roll = rng.random()
            if roll < 0.05:
                continue
            if at == rows // 2:
                last /= 2
            opened, last = last, last * (1 + rng.gauss(0, 0.001))
            high, low = max(opened, last) * 1.001, min(opened, last) * 0.999
            if 0.05 < roll < 0.08:
                high, low = low, high
            row = {
                "ts": FRIDAY_OPEN + at * step,
                "symbol": symbol,
                "open": None if 0.08 < roll < 0.10 else opened,
                "high": high,
                "low": 0.0 if 0.10 < roll < 0.12 else low,
                "close": float("nan") if 0.12 < roll < 0.14 else last,
                "volume": -1.0 if 0.14 < roll < 0.16 else 10.0,
            }
            out += [row, row] if 0.16 < roll < 0.18 else [row]
    out[5], out[6] = out[6], out[5]
    out.append({**out[0], "symbol": "ONE"})
    return pl.DataFrame(out, schema={"ts": pl.Int64, "symbol": pl.String, **COLUMNS["bars"]})


def _messy() -> dict[tuple[Kind, str], pl.DataFrame]:
    """Every fixture by kind and name."""
    frames: dict[tuple[Kind, str], pl.DataFrame] = {}
    for kind in KINDS:
        if kind == "bars":
            frames[kind, "minutes"] = _bars(1, 600, 60 * SECOND)
            frames[kind, "days"] = _bars(2, 60, 86_400 * SECOND)
        else:
            frames[kind, "messy"] = _ticks(kind, 1, 1_500)
            frames[kind, "short"] = _ticks(kind, 2, 40)
        full = next(frame for (k, _), frame in frames.items() if k == kind)
        # Whole seconds since 1970 in a column of nanoseconds
        frames[kind, "wrong unit"] = full.with_columns(pl.col("ts") // SECOND)
        # Every time cut to whole seconds, as if the rest got lost
        frames[kind, "whole seconds"] = full.with_columns(pl.col("ts") // SECOND * SECOND)
        frames[kind, "backwards"] = full.reverse()
        frames[kind, "one row"] = full.head(1)
        frames[kind, "empty"] = full.clear()
        nothing = [pl.lit(None, dtype).alias(name) for name, dtype in full.schema.items()]
        frames[kind, "all null"] = full.head(3).select(nothing)
    return frames


MESSY = _messy()
Fixtures = Callable[[Kind], dict[str, pl.DataFrame]]


@pytest.fixture
def messy() -> Fixtures:
    """The messy frames of one kind, by name."""
    return lambda kind: {name: frame for (k, name), frame in MESSY.items() if k == kind}
