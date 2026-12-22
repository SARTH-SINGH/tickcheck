"""`monotonic_timestamps`: rows whose time is before the previous row's."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

import polars as pl
from pydantic import Field

from tickcheck.checks.base import Check, Context, Rows
from tickcheck.model import KINDS, Scalar
from tickcheck.params import CheckParams, format_duration

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation


class MonotonicParams(CheckParams):
    strict: bool = Field(
        default=False,
        description="Also report a row at the same time as the previous one.",
    )


class MonotonicTimestamps(Check[MonotonicParams]):
    """A row is a violation when its time is before that of the previous row of its symbol.

    With `strict`, the same time is a violation too. Only the row that steps back is reported,
    not the ones after it.
    """

    name = "monotonic_timestamps"
    kinds = frozenset(KINDS)
    fields = {"previous_ts_ns": pl.Int64()}
    Params = MonotonicParams

    def needs(self, params: MonotonicParams, ctx: Context) -> tuple[str, ...]:
        return "ts_ns", "symbol"

    def lookback(self, params: MonotonicParams) -> Rows:
        return Rows(1)

    def polars(self, data: pl.LazyFrame, params: MonotonicParams, ctx: Context) -> pl.LazyFrame:
        now, previous = pl.col("ts_ns"), pl.col("previous_ts_ns")
        return (
            data.select("row", "symbol", "ts_ns")
            .with_columns(previous_ts_ns=now.shift(1).over("symbol", order_by="row"))
            .filter(now <= previous if params.strict else now < previous)
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: MonotonicParams, ctx: Context
    ) -> "DuckDBPyRelation":
        return con.sql(f"""
            SELECT row, symbol, ts_ns,
                lag(ts_ns) OVER (PARTITION BY symbol ORDER BY row) AS previous_ts_ns
            FROM {table}
            QUALIFY ts_ns {"<=" if params.strict else "<"} previous_ts_ns
        """)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        behind = int(violation["previous_ts_ns"] or 0) - int(violation["ts_ns"] or 0)
        if behind == 0:
            return "at the same time as the previous row"
        return f"{format_duration(behind)} before the previous row"


CHECKS = (MonotonicTimestamps(),)
