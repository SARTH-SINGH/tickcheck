"""A custom check: trades that are larger than any real one could be."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

import polars as pl
from pydantic import Field

from tickcheck.checks.base import Check, Context, Rows
from tickcheck.model import Scalar
from tickcheck.params import CheckParams

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation


class MyParams(CheckParams):
    max_size: float = Field(default=1_000_000, gt=0, description="The largest size that is fine.")


class MyCustomCheck(Check[MyParams]):
    """A trade is a violation when its size is above `max_size`.

    This text is what `tickcheck explain my_custom_check` shows.
    """

    name = "my_custom_check"
    kinds = frozenset({"trades"})
    # What a violation has besides its row, symbol and time.
    fields = {"size": pl.Float64()}
    Params = MyParams

    def needs(self, params: MyParams, ctx: Context) -> tuple[str, ...]:
        # Rows without a size are left out and counted as skipped.
        return ("size",)

    def lookback(self, params: MyParams) -> Rows:
        # No other row decides about a row.
        return Rows(0)

    def polars(
        self,
        data: pl.LazyFrame,
        params: MyParams,
        ctx: Context,
    ) -> pl.LazyFrame:
        return data.filter(pl.col("size") > params.max_size).select(
            "row", "symbol", "ts_ns", "size"
        )

    def duckdb(
        self,
        con: "DuckDBPyConnection",
        table: str,
        params: MyParams,
        ctx: Context,
    ) -> "DuckDBPyRelation":
        return con.sql(f"""
            SELECT row, symbol, ts_ns, size FROM {table}
            WHERE size > '{params.max_size!r}'::DOUBLE
        """)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        return f"size {violation['size']} is too large"
