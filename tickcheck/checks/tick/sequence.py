"""`sequence_gaps`: numbers that are missing between one message and the next."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

import polars as pl

from tickcheck.checks.base import Check, Context, Rows
from tickcheck.model import Scalar
from tickcheck.params import CheckParams

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation


class SequenceParams(CheckParams):
    pass


class SequenceGaps(Check[SequenceParams]):
    """A row is a violation when its `seq` is more than one above the `seq` of the previous row of
    the same symbol and channel.

    A number that repeats or goes back is not a gap. Rows without a channel count as one channel.
    """

    name = "sequence_gaps"
    kinds = frozenset({"trades", "quotes", "book_l2"})
    fields = {"expected": pl.Int64(), "received": pl.Int64()}
    Params = SequenceParams

    def needs(self, params: SequenceParams, ctx: Context) -> tuple[str, ...]:
        return "seq", "symbol"

    def lookback(self, params: SequenceParams) -> Rows:
        return Rows(1, by=("symbol", "channel"))

    def polars(self, data: pl.LazyFrame, params: SequenceParams, ctx: Context) -> pl.LazyFrame:
        previous = pl.col("seq").shift(1).over("symbol", "channel", order_by="row")
        # The first comparison keeps the highest number of 64 bits from wrapping around.
        return (
            data.with_columns(previous=previous)
            .filter(pl.col("seq") > pl.col("previous"), pl.col("seq") > pl.col("previous") + 1)
            .select("row", "symbol", "ts_ns", expected=pl.col("previous") + 1, received="seq")
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: SequenceParams, ctx: Context
    ) -> "DuckDBPyRelation":
        # CASE, because AND may work out both sides, and the second one can overflow.
        return con.sql(f"""
            SELECT row, symbol, ts_ns, previous + 1 AS expected, seq AS received
            FROM (
                SELECT row, symbol, ts_ns, seq,
                    lag(seq) OVER (PARTITION BY symbol, channel ORDER BY row) AS previous
                FROM {table}
            )
            WHERE CASE WHEN seq > previous THEN seq > previous + 1 END
        """)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        # Counted here, because the difference of two 64-bit numbers may not fit in 64 bits.
        expected, received = int(violation["expected"] or 0), int(violation["received"] or 0)
        return f"expected {expected}, received {received} ({received - expected} missing)"


CHECKS = (SequenceGaps(),)
