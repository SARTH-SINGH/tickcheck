"""`crossed_book` and `locked_book`: a best bid above the best ask, or equal to it."""

from abc import abstractmethod
from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar

import polars as pl

from tickcheck.checks.base import Check, Context, Keys
from tickcheck.model import Scalar
from tickcheck.params import CheckParams

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation


class BookParams(CheckParams):
    pass


class _BestPrices(Check[BookParams]):
    """Compares the best bid with the best ask of every quote or snapshot."""

    kinds = frozenset({"quotes", "book_l2"})
    fields = {"bid": pl.Float64(), "ask": pl.Float64()}
    Params = BookParams
    sql_operator: ClassVar[str]

    @abstractmethod
    def is_wrong(self, bid: pl.Expr, ask: pl.Expr) -> pl.Expr:
        """The rule. `sql_operator` is the same one for SQL."""

    def needs(self, params: BookParams, ctx: Context) -> tuple[str, ...]:
        if ctx.kind == "quotes":
            return "bid", "ask"
        return "ts_ns", "symbol", "side", "price", "size"

    def lookback(self, params: BookParams) -> Keys:
        return Keys(("symbol", "ts_ns"))

    def polars(self, data: pl.LazyFrame, params: BookParams, ctx: Context) -> pl.LazyFrame:
        if ctx.kind == "quotes":
            # A side of size 0 is empty, whatever its price says.
            best = data.filter(pl.col(size).fill_null(1) > 0 for size in ("bid_size", "ask_size"))
        else:
            bids = pl.col("price").filter(pl.col("size") > 0, pl.col("side") == "bid")
            asks = pl.col("price").filter(pl.col("size") > 0, pl.col("side") == "ask")
            best = data.group_by("symbol", "ts_ns").agg(
                pl.col("row").min(), bid=bids.max(), ask=asks.min()
            )
        return best.filter(self.is_wrong(pl.col("bid"), pl.col("ask"))).select(
            "row", "symbol", "ts_ns", "bid", "ask"
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: BookParams, ctx: Context
    ) -> "DuckDBPyRelation":
        if ctx.kind == "quotes":
            return con.sql(f"""
                SELECT row, symbol, ts_ns, bid, ask
                FROM {table}
                WHERE coalesce(bid_size, 1) > 0 AND coalesce(ask_size, 1) > 0
                    AND bid {self.sql_operator} ask
            """)
        return con.sql(f"""
            SELECT min(row) AS row, symbol, ts_ns,
                max(price) FILTER (size > 0 AND side = 'bid') AS bid,
                min(price) FILTER (size > 0 AND side = 'ask') AS ask
            FROM {table}
            GROUP BY symbol, ts_ns
            HAVING bid {self.sql_operator} ask
        """)


class CrossedBook(_BestPrices):
    """A quote or snapshot is a violation when its best bid is above its best ask.

    A side of size 0 is empty and is left out. The rows of a snapshot are those with the same
    symbol and time, and it is reported once, at its first row.
    """

    name = "crossed_book"
    sql_operator = ">"

    def is_wrong(self, bid: pl.Expr, ask: pl.Expr) -> pl.Expr:
        return bid > ask

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        return f"bid {violation['bid']} is above ask {violation['ask']}"


class LockedBook(_BestPrices):
    """A quote or snapshot is a violation when its best bid equals its best ask.

    A side of size 0 is empty and is left out. The rows of a snapshot are those with the same
    symbol and time, and it is reported once, at its first row.
    """

    name = "locked_book"
    sql_operator = "="

    def is_wrong(self, bid: pl.Expr, ask: pl.Expr) -> pl.Expr:
        return bid == ask

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        return f"bid and ask are both {violation['bid']}"


CHECKS = (CrossedBook(), LockedBook())
