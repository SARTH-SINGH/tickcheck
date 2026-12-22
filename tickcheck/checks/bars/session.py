"""`out_of_session`: trades at a time when the market is closed."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

import polars as pl
from pydantic import Field

from tickcheck.checks.base import Check, Context, Rows
from tickcheck.model import Scalar, format_ts
from tickcheck.params import CheckParams

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation


class OutOfSessionParams(CheckParams):
    include_close: bool = Field(
        default=False,
        description="Whether a trade exactly at the close is fine, as the closing print of an "
        "auction may be.",
    )


class OutOfSession(Check[OutOfSessionParams]):
    """A trade is a violation unless there is a session with open <= time < close.

    Sessions follow the clock changes, half days, holidays and lunch breaks of the exchange. A time
    that its calendar doesn't cover is outside.
    """

    name = "out_of_session"
    kinds = frozenset({"trades"})
    fields = {"close_ns": pl.Int64()}
    Params = OutOfSessionParams

    def needs(self, params: OutOfSessionParams, ctx: Context) -> tuple[str, ...]:
        return ("ts_ns",)

    def problem(self, params: OutOfSessionParams, ctx: Context) -> str | None:
        return None if ctx.sessions else "needs sessions in the config, such as XNYS"

    def lookback(self, params: OutOfSessionParams) -> Rows:
        return Rows(0)

    def polars(self, data: pl.LazyFrame, params: OutOfSessionParams, ctx: Context) -> pl.LazyFrame:
        assert ctx.sessions is not None  # noqa: S101 (`problem` refuses that)
        ts, close = pl.col("ts_ns"), pl.col("close_ns")
        late = ts > close if params.include_close else ts >= close
        return (
            ctx.sessions.join_polars(data)
            .filter(close.is_null() | late)
            .select("row", "symbol", "ts_ns", "close_ns")
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: OutOfSessionParams, ctx: Context
    ) -> "DuckDBPyRelation":
        assert ctx.sessions is not None  # noqa: S101 (`problem` refuses that)
        return con.sql(f"""
            SELECT row, symbol, ts_ns, close_ns FROM ({ctx.sessions.join_sql(table)})
            WHERE close_ns IS NULL OR ts_ns {">" if params.include_close else ">="} close_ns
        """)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        closed = violation["close_ns"]
        if not isinstance(closed, int):
            return "no session is known before this time"
        return f"the market closed at {format_ts(closed)} and had not opened again"


CHECKS = (OutOfSession(),)
