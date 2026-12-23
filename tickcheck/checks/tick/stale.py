"""`stale_quotes`: long stretches of open market without a new quote."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

import polars as pl
from pydantic import Field

from tickcheck.checks.base import Check, Context, Everything, Rows
from tickcheck.model import ConfigError, Scalar
from tickcheck.params import CheckParams, Duration, Moment, format_duration, parse_duration

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation

_MOST: Final = 2**63 - 1


class StaleParams(CheckParams):
    max_gap: Duration = Field(
        default=parse_duration("60s"),
        description="The longest open-market time between two quotes of a symbol that is fine.",
    )
    end: Moment | None = Field(
        default=None,
        description="When the recording ended. With it, the time after a symbol's last quote "
        "counts too.",
    )


class StaleQuotes(Check[StaleParams]):
    """A quote is a violation when the market was open for longer than `max_gap` since the previous
    quote of its symbol.

    Only the times in the data count, never today's date. Nights, weekends and holidays don't
    count when the config has sessions. Without sessions the market is taken to be always open.
    """

    name = "stale_quotes"
    kinds = frozenset({"quotes"})
    fields = {"gap_ns": pl.Int64(), "at_end": pl.Boolean()}
    Params = StaleParams

    def needs(self, params: StaleParams, ctx: Context) -> tuple[str, ...]:
        return "ts_ns", "symbol"

    def problem(self, params: StaleParams, ctx: Context) -> str | None:
        try:
            _open_time(params.end, ctx)
        except ConfigError as error:
            return f"end: {error}"
        return None

    def lookback(self, params: StaleParams) -> Rows | Everything:
        # Which quote is the last of its symbol is only known at the end.
        return Rows(1) if params.end is None else Everything()

    def polars(self, data: pl.LazyFrame, params: StaleParams, ctx: Context) -> pl.LazyFrame:
        # 128 bits, because without sessions broken times can be further apart than 64 bits hold.
        now = pl.col("open_time_ns").cast(pl.Int128)
        times = data.select("row", "symbol", "ts_ns")
        if ctx.sessions is None:
            times = times.with_columns(open_time_ns="ts_ns")
        else:
            times = ctx.sessions.join_polars(times)
        found = [
            times.with_columns(
                gap=now - now.shift(1).over("symbol", order_by="row"), at_end=pl.lit(False)
            )
        ]
        end = _open_time(params.end, ctx)
        if end is not None:
            last = times.filter(pl.col("row") == pl.col("row").max().over("symbol"))
            found.append(last.with_columns(gap=pl.lit(end, pl.Int128) - now, at_end=pl.lit(True)))
        gap_ns = pl.min_horizontal("gap", pl.lit(_MOST, pl.Int128)).cast(pl.Int64)
        return pl.concat(
            part.filter(pl.col("gap") > params.max_gap).select(
                "row", "symbol", "ts_ns", gap_ns=gap_ns, at_end="at_end"
            )
            for part in found
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: StaleParams, ctx: Context
    ) -> "DuckDBPyRelation":
        if ctx.sessions is None:
            times = f"SELECT row, symbol, ts_ns, ts_ns AS open_time_ns FROM {table}"
        else:
            times = ctx.sessions.join_sql(f"(SELECT row, symbol, ts_ns FROM {table})")
        found = """
            SELECT row, symbol, ts_ns, false AS at_end, open_time_ns::HUGEINT
                - lag(open_time_ns) OVER (PARTITION BY symbol ORDER BY row) AS gap
            FROM times
        """
        end = _open_time(params.end, ctx)
        if end is not None:
            found += f"""
                UNION ALL
                SELECT row, symbol, ts_ns, true, {end}::HUGEINT - open_time_ns
                FROM (FROM times QUALIFY row = max(row) OVER (PARTITION BY symbol))
            """
        return con.sql(f"""
            WITH times AS ({times}), found AS ({found})
            SELECT row, symbol, ts_ns, least(gap, {_MOST})::BIGINT AS gap_ns, at_end
            FROM found
            WHERE gap > {params.max_gap}
        """)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        length = f"{format_duration(int(violation['gap_ns'] or 0))} of open market"
        if violation["at_end"]:
            return f"no quote after this one in {length}"
        return f"{length} since the previous quote"


def _open_time(end: int | None, ctx: Context) -> int | None:
    return end if end is None or ctx.sessions is None else ctx.sessions.open_time(end)


CHECKS = (StaleQuotes(),)
