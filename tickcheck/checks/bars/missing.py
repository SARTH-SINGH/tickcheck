"""`missing_bars`: holes between the first and the last bar of a symbol."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

import polars as pl
from pydantic import Field, field_validator

from tickcheck.checks.base import Check, Context, Everything
from tickcheck.model import NS_PER_UNIT, Scalar, format_ts
from tickcheck.params import CheckParams, Duration, format_duration
from tickcheck.sessions import SessionTable

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation

_DAY: Final = NS_PER_UNIT["d"]
_SPANS: Final = "tickcheck_bar_spans"


class MissingBarsParams(CheckParams):
    interval: Duration | None = Field(
        default=None,
        description="The length of a bar, at most `1d`. By default the most common time from one "
        "bar of a symbol to the next.",
    )

    @field_validator("interval")
    @classmethod
    def _possible(cls, value: int | None) -> int | None:
        if value is not None and not 0 < value <= _DAY:
            raise ValueError("a bar is longer than 0s and at most 1d")
        return value


class MissingBars(Check[MissingBarsParams]):
    """A violation is one or more bars in a row that should be there and aren't.

    Every session is cut into intervals from its open on, and each one between the first and the
    last bar of a symbol should have a bar. The time of a violation is the first missing interval.
    """

    name = "missing_bars"
    kinds = frozenset({"bars"})
    fields = {"missing": pl.Int64(), "interval_ns": pl.Int64(), "next_ts_ns": pl.Int64()}
    Params = MissingBarsParams

    def needs(self, params: MissingBarsParams, ctx: Context) -> tuple[str, ...]:
        return ("symbol", "ts_ns")

    def problem(self, params: MissingBarsParams, ctx: Context) -> str | None:
        if ctx.sessions:
            return None
        return "needs sessions in the config, such as XNYS, or 24/7 for a market that never closes"

    def lookback(self, params: MissingBarsParams) -> Everything:
        # A bar is only missing if it doesn't come later either.
        return Everything()

    def polars(self, data: pl.LazyFrame, params: MissingBarsParams, ctx: Context) -> pl.LazyFrame:
        assert ctx.sessions is not None  # noqa: S101 (`problem` refuses that)
        ts, opened = pl.col("ts_ns"), pl.col("open_ns")
        interval = params.interval or _usual_polars(data, ctx.sessions)
        # The number of the bar in its session, counted from 0
        number = pl.max_horizontal(ts - opened, 0) // interval
        in_session = number + 1 < pl.col("bars")
        after = pl.when(in_session).then(opened + (number + 1) * interval)
        bars = (
            data.select("symbol", "ts_ns")
            .sort("ts_ns")
            .join_asof(
                _spans(ctx.sessions, interval).lazy(),
                left_on="ts_ns",
                right_on="close_ns",
                strategy="forward",
                allow_exact_matches=False,
            )
            .filter(opened - _early(interval) <= ts)
            .select(
                "symbol",
                "ts_ns",
                place=pl.col("bars_before") + number,
                expected=after.otherwise(pl.col("next_open_ns")),
            )
        )
        previous = pl.col("place", "expected").shift(1).over("symbol", order_by="ts_ns")
        return (
            bars.with_columns(previous.name.prefix("previous_"))
            .with_columns(missing=pl.col("place") - pl.col("previous_place") - 1)
            .filter(pl.col("missing") > 0)
            .select(
                pl.lit(None, pl.Int64).alias("row"),
                "symbol",
                pl.col("previous_expected").alias("ts_ns"),
                "missing",
                pl.lit(interval, pl.Int64).alias("interval_ns"),
                ts.alias("next_ts_ns"),
            )
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: MissingBarsParams, ctx: Context
    ) -> "DuckDBPyRelation":
        assert ctx.sessions is not None  # noqa: S101 (`problem` refuses that)
        interval = params.interval or _usual_duckdb(con, table, ctx.sessions)
        spans = _spans(ctx.sessions, interval)
        con.register(f"{_SPANS}_input", spans)
        try:
            con.execute(f"CREATE OR REPLACE TABLE {_SPANS} AS SELECT * FROM {_SPANS}_input")
        finally:
            con.unregister(f"{_SPANS}_input")
        return con.sql(f"""
            WITH numbered AS (
                SELECT d.symbol, d.ts_ns, s.*,
                    greatest(d.ts_ns - s.open_ns, 0) // {interval} AS number
                FROM {table} AS d ASOF JOIN {_SPANS} AS s ON d.ts_ns < s.close_ns
                WHERE s.open_ns - {_early(interval)} <= d.ts_ns
            ), placed AS (
                SELECT symbol, ts_ns, bars_before + number AS place,
                    CASE WHEN number + 1 < bars THEN open_ns + (number + 1) * {interval}
                        ELSE next_open_ns END AS expected
                FROM numbered
            ), pairs AS (
                SELECT symbol, ts_ns, place - lag(place) OVER previous - 1 AS missing,
                    lag(expected) OVER previous AS expected
                FROM placed WINDOW previous AS (PARTITION BY symbol ORDER BY ts_ns)
            )
            SELECT CAST(NULL AS BIGINT) AS row, symbol, expected AS ts_ns, missing,
                CAST({interval} AS BIGINT) AS interval_ns, ts_ns AS next_ts_ns
            FROM pairs WHERE missing > 0
        """)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        missing, interval, following = (violation[name] for name in self.fields)
        assert isinstance(interval, int)  # noqa: S101 (for the type checker)
        assert isinstance(following, int)  # noqa: S101
        bars = "1 bar" if missing == 1 else f"{missing} bars"
        verb = "is" if missing == 1 else "are"
        length = format_duration(interval)
        return f"{bars} of {length} {verb} missing, the next is at {format_ts(following)}"


def _usual_polars(data: pl.LazyFrame, sessions: SessionTable) -> int:
    """The most common time between two bars of a symbol. Of several, the shortest."""
    ts, (first, last) = pl.col("ts_ns"), _known(sessions)
    step = ts - ts.shift(1).over("symbol", order_by="ts_ns")
    steps = data.filter(ts >= first, ts < last).select(step=step).filter(pl.col("step") > 0)
    usual = steps.group_by("step").len().sort("len", "step", descending=[True, False]).head(1)
    return _length(usual.collect()["step"].to_list())


def _usual_duckdb(con: "DuckDBPyConnection", table: str, sessions: SessionTable) -> int:
    first, last = _known(sessions)
    usual = con.execute(f"""
        SELECT step FROM (
            SELECT ts_ns - lag(ts_ns) OVER (PARTITION BY symbol ORDER BY ts_ns) AS step
            FROM {table} WHERE ts_ns >= {first} AND ts_ns < {last}
        )
        WHERE step > 0 GROUP BY step ORDER BY count(*) DESC, step LIMIT 1
    """).fetchall()
    return _length([step for (step,) in usual])


def _known(sessions: SessionTable) -> tuple[int, int]:
    """From the first open to the last close. Broken times outside would overflow a difference."""
    first, last = sessions.frame["open_ns"].min(), sessions.frame["close_ns"].max()
    return (first, last) if isinstance(first, int) and isinstance(last, int) else (0, 0)


def _length(steps: list[int]) -> int:
    # Without a step nothing can be missing, so any length will do.
    return min(steps[0], _DAY) if steps else _DAY


def _early(interval: int) -> int:
    """How long before the open a bar may be stamped: daily ones often are at midnight."""
    return _DAY - 1 if interval == _DAY else 0


def _spans(sessions: SessionTable, interval: int) -> pl.DataFrame:
    """The sessions, with the number of bars each should have and how many come before it.

    For daily bars, the sessions that open on one UTC date are one, because a lunch break doesn't
    make a second bar.
    """
    opened, closed = pl.col("open_ns"), pl.col("close_ns")
    spans = sessions.frame.lazy().select(opened, closed)
    if interval == _DAY:
        days = spans.group_by(date=opened // _DAY)
        spans = days.agg(opened.min(), closed.max()).sort("open_ns")
    bars = (closed - opened + interval - 1) // interval
    return spans.select(
        opened,
        closed,
        bars=bars,
        bars_before=bars.cum_sum() - bars,
        next_open_ns=opened.shift(-1),
    ).collect()


CHECKS = (MissingBars(),)
