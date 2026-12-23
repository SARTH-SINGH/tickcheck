"""`timestamp_resolution`: times in the wrong unit, or less precise than they should be."""

from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING, Final

import polars as pl
from pydantic import Field

from tickcheck.checks.base import Check, Context, Everything, Rows
from tickcheck.model import KINDS, NS_PER_UNIT, Scalar, TimeUnit, format_ts
from tickcheck.params import CheckParams, Moment, parse_moment

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation

_FINEST_FIRST: Final[tuple[TimeUnit, ...]] = ("ns", "us", "ms", "s", "d")


class ResolutionParams(CheckParams):
    earliest: Moment = Field(
        default=parse_moment("1971-01-01"),
        description="Times before this are not plausible. Real times read in too fine a unit "
        "almost always end up in 1970.",
    )
    latest: Moment = Field(
        default=parse_moment("2100-01-01"),
        description="Times after this are not plausible.",
    )
    expected_unit: TimeUnit | None = Field(
        default=None,
        description="The precision the times should have. When all of them are whole numbers of a "
        "longer unit, that is reported once. By default this isn't checked.",
    )


class TimestampResolution(Check[ResolutionParams]):
    """A row is a violation when its time is before `earliest` or after `latest`. The finding names
    the unit that would make the time plausible, if there is one.

    With `expected_unit`, the first plausible row is a violation as well when every plausible time
    in the data is a whole number of a longer unit, such as seconds where milliseconds are expected.
    """

    name = "timestamp_resolution"
    kinds = frozenset(KINDS)
    fields = {"likely_unit": pl.String(), "actual_unit": pl.String()}
    Params = ResolutionParams

    def needs(self, params: ResolutionParams, ctx: Context) -> tuple[str, ...]:
        return ("ts_ns",)

    def problem(self, params: ResolutionParams, ctx: Context) -> str | None:
        return "earliest is after latest" if params.earliest > params.latest else None

    def lookback(self, params: ResolutionParams) -> Rows | Everything:
        return Rows(0) if params.expected_unit is None else Everything()

    def polars(self, data: pl.LazyFrame, params: ResolutionParams, ctx: Context) -> pl.LazyFrame:
        ts = pl.col("ts_ns")
        plausible = ts.is_between(params.earliest, params.latest)
        likely = pl.coalesce(
            pl.lit(None, pl.String),
            *(
                pl.when(ts.is_between(low, high)).then(pl.lit(unit))
                for unit, low, high in _other_units(params, ctx)
            ),
        )
        found = data.filter(~plausible).select(
            "row", "symbol", "ts_ns", likely_unit=likely, actual_unit=pl.lit(None, pl.String)
        )
        coarser = _coarser_units(params)
        if not coarser:
            return found
        actual = pl.coalesce(
            pl.when((ts % NS_PER_UNIT[unit] == 0).all()).then(pl.lit(unit)) for unit in coarser
        )
        times = data.filter(plausible).select("row", "symbol", "ts_ns")
        whole = times.select(pl.col("row").min(), actual_unit=actual)
        first = times.join(whole.filter(pl.col("actual_unit").is_not_null()), on="row")
        return pl.concat(
            [
                found,
                first.select(
                    "row",
                    "symbol",
                    "ts_ns",
                    pl.lit(None, pl.String).alias("likely_unit"),
                    "actual_unit",
                ),
            ]
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: ResolutionParams, ctx: Context
    ) -> "DuckDBPyRelation":
        plausible = f"ts_ns BETWEEN {params.earliest} AND {params.latest}"
        likely = " ".join(
            f"WHEN ts_ns BETWEEN {low} AND {high} THEN '{unit}'"
            for unit, low, high in _other_units(params, ctx)
        )
        # WHEN false, because a CASE can't be empty, and there may be no other unit.
        query = f"""
            SELECT row, symbol, ts_ns, CASE {likely} WHEN false THEN '' END AS likely_unit,
                NULL::VARCHAR AS actual_unit
            FROM {table} WHERE NOT ({plausible})
        """
        coarser = _coarser_units(params)
        if coarser:
            actual = " ".join(
                f"WHEN bool_and(ts_ns % {NS_PER_UNIT[unit]} = 0) THEN '{unit}'" for unit in coarser
            )
            query += f"""
                UNION ALL
                SELECT row, symbol, ts_ns, NULL, unit
                FROM {table} JOIN (
                    SELECT min(row) AS row, CASE {actual} END AS unit
                    FROM {table} WHERE {plausible}
                ) USING (row)
                WHERE unit IS NOT NULL
            """
        return con.sql(query)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        if violation["actual_unit"] is not None:
            return f"every plausible time is a whole number of {violation['actual_unit']}"
        message = f"{format_ts(int(violation['ts_ns'] or 0))} is not plausible"
        if violation["likely_unit"] is not None:
            message += f", but it is if ts counts {violation['likely_unit']}"
        return message


def _other_units(params: ResolutionParams, ctx: Context) -> Iterator[tuple[TimeUnit, int, int]]:
    """For each other unit, the first and last `ts_ns` that would be plausible in it.

    A number n in the input became n x `stored`. In another unit it would be n x `size`, so the
    limits are worked out for n and turned back. That way no time is multiplied or divided.
    """
    stored = NS_PER_UNIT[ctx.ts_unit]
    for unit in _FINEST_FIRST:
        size = NS_PER_UNIT[unit]
        first, last = -(-params.earliest // size), params.latest // size
        low, high = max(first * stored, -(2**63)), min(last * stored, 2**63 - 1)
        if unit != ctx.ts_unit and low <= high:
            yield unit, low, high


def _coarser_units(params: ResolutionParams) -> list[TimeUnit]:
    """Longer units than expected, the longest first."""
    if params.expected_unit is None:
        return []
    return list(reversed(_FINEST_FIRST[_FINEST_FIRST.index(params.expected_unit) + 1 :]))


CHECKS = (TimestampResolution(),)
