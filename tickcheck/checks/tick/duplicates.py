"""`duplicate_rows`: rows that repeat an earlier one."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

import polars as pl
from pydantic import Field

from tickcheck.checks.base import Check, Context, Keys
from tickcheck.model import COLUMNS, KINDS, Scalar
from tickcheck.params import CheckParams

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation


class DuplicateParams(CheckParams):
    key: tuple[str, ...] | None = Field(
        default=None,
        min_length=1,
        description="The columns that make a row the same as another of its symbol. By default "
        "all of them.",
    )


class DuplicateRows(Check[DuplicateParams]):
    """A row is a violation when an earlier row of its symbol has the same values in every column
    of `key`.

    The first of them is fine. Two missing values count as the same, but a row without any value
    in the key is not judged.
    """

    name = "duplicate_rows"
    kinds = frozenset(KINDS)
    fields = {"first_row": pl.Int64()}
    Params = DuplicateParams

    def needs_any(self, params: DuplicateParams, ctx: Context) -> tuple[str, ...]:
        return _columns(params.key or ("ts", "symbol", *COLUMNS[ctx.kind]))

    def problem(self, params: DuplicateParams, ctx: Context) -> str | None:
        known = ("ts", "symbol", *COLUMNS[ctx.kind])
        for name in params.key or ():
            if name not in known:
                return f"{name!r} is not a column of {ctx.kind}. Use {', '.join(known)}"
        return None

    def lookback(self, params: DuplicateParams) -> Keys:
        # Rows that are the same in every column are also the same in these two.
        return Keys(_with_symbol(_columns(params.key or ("ts", "symbol"))))

    def polars(self, data: pl.LazyFrame, params: DuplicateParams, ctx: Context) -> pl.LazyFrame:
        same = _with_symbol(self.needs_any(params, ctx))
        return (
            data.with_columns(first_row=pl.col("row").min().over(same))
            .filter(pl.col("row") > pl.col("first_row"))
            .select("row", "symbol", "ts_ns", "first_row")
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: DuplicateParams, ctx: Context
    ) -> "DuckDBPyRelation":
        same = ", ".join(_with_symbol(self.needs_any(params, ctx)))
        return con.sql(f"""
            SELECT row, symbol, ts_ns, min(row) OVER (PARTITION BY {same}) AS first_row
            FROM {table}
            QUALIFY row > first_row
        """)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        return f"same as row {violation['first_row']}"


def _columns(key: tuple[str, ...]) -> tuple[str, ...]:
    """The names inside the normalized table."""
    return tuple("ts_ns" if name == "ts" else name for name in key)


def _with_symbol(columns: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(("symbol", *columns)))


CHECKS = (DuplicateRows(),)
