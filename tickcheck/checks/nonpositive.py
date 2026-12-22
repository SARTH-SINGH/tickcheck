"""`nonpositive_values`: prices and sizes that are zero or negative."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

import polars as pl
from pydantic import Field

from tickcheck.checks.base import Check, Context, Rows
from tickcheck.model import COLUMNS, KINDS, Kind, Scalar
from tickcheck.params import CheckParams

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation

_DEFAULT: Final[Mapping[Kind, tuple[str, ...]]] = {
    "trades": ("price", "size"),
    "quotes": ("bid", "bid_size", "ask", "ask_size"),
    "book_l2": ("price", "size"),
    "bars": ("open", "high", "low", "close"),
}


class NonpositiveParams(CheckParams):
    columns: tuple[str, ...] | None = Field(
        default=None,
        min_length=1,
        description="The columns to look at. By default every price and size, and for bars the "
        "four prices.",
    )


class NonpositiveValues(Check[NonpositiveParams]):
    """A row is a violation when a price or size is zero or negative.

    In an order book a size of 0 is fine, because it means that the level is empty. The volume of a
    bar is only looked at when `columns` names it. A missing value is never a violation.
    """

    name = "nonpositive_values"
    kinds = frozenset(KINDS)
    fields = {"column": pl.String(), "value": pl.Float64()}
    Params = NonpositiveParams

    def needs_any(self, params: NonpositiveParams, ctx: Context) -> tuple[str, ...]:
        return params.columns or _DEFAULT[ctx.kind]

    def problem(self, params: NonpositiveParams, ctx: Context) -> str | None:
        numbers = [name for name, dtype in COLUMNS[ctx.kind].items() if dtype == pl.Float64]
        for name in params.columns or ():
            if name not in numbers:
                return f"{name!r} is not a price or size of {ctx.kind}. Use {', '.join(numbers)}"
        return None

    def lookback(self, params: NonpositiveParams) -> Rows:
        return Rows(0)

    def polars(self, data: pl.LazyFrame, params: NonpositiveParams, ctx: Context) -> pl.LazyFrame:
        columns = self.needs_any(params, ctx)
        bad = {
            name: pl.col(name) < 0 if _may_be_zero(name, ctx) else pl.col(name) <= 0
            for name in columns
        }
        return data.filter(pl.any_horizontal(bad.values())).select(
            "row",
            "symbol",
            "ts_ns",
            column=pl.coalesce(pl.when(is_bad).then(pl.lit(name)) for name, is_bad in bad.items()),
            value=pl.coalesce(pl.when(is_bad).then(pl.col(name)) for name, is_bad in bad.items()),
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: NonpositiveParams, ctx: Context
    ) -> "DuckDBPyRelation":
        columns = self.needs_any(params, ctx)
        bad = {
            name: f"{name} < 0" if _may_be_zero(name, ctx) else f"{name} <= 0" for name in columns
        }
        names = " ".join(f"WHEN {is_bad} THEN '{name}'" for name, is_bad in bad.items())
        values = " ".join(f"WHEN {is_bad} THEN {name}" for name, is_bad in bad.items())
        return con.sql(f"""
            SELECT row, symbol, ts_ns, CASE {names} END AS "column", CASE {values} END AS value
            FROM {table}
            WHERE {" OR ".join(bad.values())}
        """)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        return f"{violation['column']} is {violation['value']}"


def _may_be_zero(name: str, ctx: Context) -> bool:
    # In a book, size 0 means that the level is empty.
    return ctx.kind == "book_l2" and name == "size"


CHECKS = (NonpositiveValues(),)
