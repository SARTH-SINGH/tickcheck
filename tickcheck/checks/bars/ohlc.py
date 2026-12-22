"""`ohlc_consistency`: bars whose own numbers contradict each other."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

import polars as pl

from tickcheck.checks.base import Check, Context, Rows
from tickcheck.model import COLUMNS, Scalar
from tickcheck.params import CheckParams

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation

# The first follows from the others, unless the open and the close are missing.
_PRICES: Final = (
    ("low", "high"),
    ("low", "open"),
    ("low", "close"),
    ("open", "high"),
    ("close", "high"),
)
"""Pairs of columns, where the first must not be above the second."""
_VOLUME: Final = "volume >= 0"


class OhlcParams(CheckParams):
    pass


class OhlcConsistency(Check[OhlcParams]):
    """A bar is a violation unless low <= open <= high, low <= close <= high and volume >= 0.

    Equal values are fine. A bar is reported once, with every rule it breaks.
    """

    name = "ohlc_consistency"
    kinds = frozenset({"bars"})
    fields = {"rules": pl.String(), **COLUMNS["bars"]}
    Params = OhlcParams

    def needs_any(self, params: OhlcParams, ctx: Context) -> tuple[str, ...]:
        return ("low", "high", "volume")  # Every rule is about one of these.

    def lookback(self, params: OhlcParams) -> Rows:
        return Rows(0)

    def polars(self, data: pl.LazyFrame, params: OhlcParams, ctx: Context) -> pl.LazyFrame:
        broken = {f"{a} <= {b}": pl.col(a) > pl.col(b) for a, b in _PRICES}
        broken[_VOLUME] = pl.col("volume") < 0
        names = [pl.when(is_broken).then(pl.lit(name)) for name, is_broken in broken.items()]
        return data.filter(pl.any_horizontal(broken.values())).select(
            "row",
            "symbol",
            "ts_ns",
            pl.concat_str(names, separator=", ", ignore_nulls=True).alias("rules"),
            *COLUMNS["bars"],
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: OhlcParams, ctx: Context
    ) -> "DuckDBPyRelation":
        broken = {f"{a} <= {b}": f'"{a}" > "{b}"' for a, b in _PRICES}
        broken[_VOLUME] = "volume < 0"
        names = ", ".join(f"CASE WHEN {rule} THEN '{name}' END" for name, rule in broken.items())
        return con.sql(f"""
            SELECT row, symbol, ts_ns, concat_ws(', ', {names}) AS rules,
                {", ".join(f'"{column}"' for column in COLUMNS["bars"])}
            FROM {table}
            WHERE {" OR ".join(broken.values())}
        """)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        parts = []
        for rule in str(violation["rules"]).split(", "):
            if rule == _VOLUME:
                parts.append(f"volume {violation['volume']} is negative")
                continue
            first, second = rule.split(" <= ")
            if first == "low":
                parts.append(f"low {violation['low']} is above {second} {violation[second]}")
            else:
                parts.append(f"{first} {violation[first]} is above high {violation['high']}")
        return ", ".join(parts)


CHECKS = (OhlcConsistency(),)
