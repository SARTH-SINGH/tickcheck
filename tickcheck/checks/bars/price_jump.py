"""`price_jump`: a close far away from the one before it, as after a split."""

import math
from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

import polars as pl
from pydantic import Field

from tickcheck.checks.base import Check, Context, Rows
from tickcheck.model import Scalar
from tickcheck.params import CheckParams

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation

_NEW_PER_OLD: Final = (2, 3, 4, 5, 6, 7, 8, 10, 15, 20, 25, 30, 40, 50, 100)
SPLITS: Final[Mapping[str, float]] = {
    "5:4": 4 / 5,
    "3:2": 2 / 3,
    "5:2": 2 / 5,
    **{f"{n}:1": 1 / n for n in _NEW_PER_OLD},
    **{f"1:{n}": float(n) for n in _NEW_PER_OLD},
}
"""New shares for old ones, and what that multiplies the price by."""

TOLERANCE: Final = 0.05
"""How far from the exact number a move may be to look like a split, because the market moves too.
Small enough that no move fits two splits."""


class PriceJumpParams(CheckParams):
    threshold: float = Field(
        default=0.2,
        gt=0,
        le=700,  # Beyond it, the ratio doesn't fit in a float.
        description="The largest move that is fine, as the natural logarithm of the close divided "
        "by the close before it. 0.2 is about 22 % up or 18 % down.",
    )


class PriceJump(Check[PriceJumpParams]):
    """A bar is a violation when |ln(close / previous close)| > threshold.

    The previous close is the one of the bar before it with the same symbol. A move within 5 % of a
    common split is reported with its name, such as 2:1.
    """

    name = "price_jump"
    kinds = frozenset({"bars"})
    fields = {"previous_close": pl.Float64(), "close": pl.Float64(), "split": pl.String()}
    Params = PriceJumpParams

    def needs(self, params: PriceJumpParams, ctx: Context) -> tuple[str, ...]:
        return ("symbol", "close")

    def lookback(self, params: PriceJumpParams) -> Rows:
        return Rows(1)

    def polars(self, data: pl.LazyFrame, params: PriceJumpParams, ctx: Context) -> pl.LazyFrame:
        lowest, highest = _limits(params.threshold)
        ratio = pl.col("close") / pl.col("previous_close")
        splits = (
            pl.when(ratio.is_between(*_near(factor))).then(pl.lit(name))
            for name, factor in SPLITS.items()
        )
        return (
            data.with_columns(
                previous_close=pl.col("close").shift(1).over("symbol", order_by="row")
            )
            .filter(pl.col("close") > 0, pl.col("previous_close") > 0)
            .filter((ratio < lowest) | (ratio > highest))
            .select("row", "symbol", "ts_ns", "previous_close", "close", split=pl.coalesce(splits))
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: PriceJumpParams, ctx: Context
    ) -> "DuckDBPyRelation":
        lowest, highest = _limits(params.threshold)
        splits = " ".join(
            "WHEN ratio BETWEEN {} AND {} THEN '{}'".format(*map(_sql, _near(factor)), name)
            for name, factor in SPLITS.items()
        )
        return con.sql(f"""
            WITH pairs AS (
                SELECT row, symbol, ts_ns, close,
                    lag(close) OVER (PARTITION BY symbol ORDER BY row) AS previous_close
                FROM {table}
            ), moves AS (
                SELECT *, close / previous_close AS ratio
                FROM pairs WHERE close > 0 AND previous_close > 0
            )
            SELECT row, symbol, ts_ns, previous_close, close, CASE {splits} END AS split
            FROM moves
            WHERE ratio < {_sql(lowest)} OR ratio > {_sql(highest)}
        """)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        before, after = violation["previous_close"], violation["close"]
        assert isinstance(before, float)  # noqa: S101 (for the type checker)
        assert isinstance(after, float)  # noqa: S101
        text = f"close went from {before} to {after} (x{after / before:.4g})"
        return f"{text}, like a {violation['split']} split" if violation["split"] else text


def _limits(threshold: float) -> tuple[float, float]:
    """The smallest and the largest ratio whose logarithm is within the threshold.

    Found here, so that the engines only divide and compare. Those are exact everywhere, while the
    last digit of a logarithm may depend on the system.
    """
    lowest, highest = math.exp(-threshold), math.exp(threshold)
    while math.log(highest) > threshold:
        highest = math.nextafter(highest, 0)
    while math.log(following := math.nextafter(highest, math.inf)) <= threshold:
        highest = following
    while math.log(lowest) < -threshold:
        lowest = math.nextafter(lowest, 1)
    while math.log(following := math.nextafter(lowest, 0)) >= -threshold:
        lowest = following
    return lowest, highest


def _near(factor: float) -> tuple[float, float]:
    return factor * (1 - TOLERANCE), factor * (1 + TOLERANCE)


def _sql(number: float) -> str:
    # A plain 0.8 would be a decimal and not a float.
    return f"'{number!r}'::DOUBLE"


CHECKS = (PriceJump(),)
