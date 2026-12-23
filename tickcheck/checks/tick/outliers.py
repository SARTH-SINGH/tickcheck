"""`outlier_prints`: trades far away from the ones just before them."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

import numpy as np
import numpy.typing as npt
import polars as pl
from pydantic import Field

from tickcheck.checks.base import Check, Context, Rows
from tickcheck.model import Scalar
from tickcheck.params import CheckParams

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation

_SCALE: Final = 1.4826
"""Makes the MAD of normally distributed numbers equal to their standard deviation."""
_CELLS: Final = 4_000_000
"""How many prices to hold in windows at a time, about 32 MB."""


class OutlierParams(CheckParams):
    window: int = Field(
        default=50, ge=1, le=10_000, description="How many earlier trades to compare with."
    )
    k: float = Field(
        default=12.0,
        gt=0,
        allow_inf_nan=False,
        description="How many times the usual spread a price may be away from the median.",
    )
    floor: float = Field(
        default=0.0005,
        ge=0,
        allow_inf_nan=False,
        description="The least spread to assume, as a share of the median. It keeps small moves "
        "after a flat price from being outliers.",
    )
    min_trades: int = Field(
        default=20,
        ge=1,
        description="How many earlier trades there must be before a trade is judged.",
    )


class OutlierPrints(Check[OutlierParams]):
    """A trade is a violation when its price is further than `k` x 1.4826 x the spread from the
    median of the `window` trades before it. The spread is the median absolute deviation (MAD) of
    those trades, but at least `floor` x the median.

    The trade itself is not in the window, and neither are trades without a price. A trade with
    fewer than `min_trades` before it is not judged.
    """

    name = "outlier_prints"
    kinds = frozenset({"trades"})
    fields = {"price": pl.Float64(), "median": pl.Float64(), "allowed": pl.Float64()}
    Params = OutlierParams

    def needs(self, params: OutlierParams, ctx: Context) -> tuple[str, ...]:
        return "price", "symbol"

    def problem(self, params: OutlierParams, ctx: Context) -> str | None:
        if params.min_trades > params.window:
            return f"min_trades is {params.min_trades}, more than the window of {params.window}"
        return None

    def lookback(self, params: OutlierParams) -> Rows:
        return Rows(params.window)

    def polars(self, data: pl.LazyFrame, params: OutlierParams, ctx: Context) -> pl.LazyFrame:
        price, median = pl.col("price"), pl.col("median")
        # `rolling_median` rounds differently when the two middle prices are far apart. Halves are
        # added, as DuckDB does, because the sum of two very large prices would be infinite.
        lower, higher = (
            price.rolling_quantile(
                0.5, side, window_size=params.window, min_samples=params.min_trades
            )
            for side in ("lower", "higher")
        )
        limit = params.k * _SCALE
        least = params.floor * median.abs()
        # The spread takes longest, so only for prices that the floor alone doesn't settle.
        unsettled = (price - median).abs() > limit * least
        spread = (
            pl.struct(price, median, unsettled.fill_null(False).alias("unsettled"))
            .map_batches(lambda rows: _spreads(rows, params.window), return_dtype=pl.Float64)
            .over("symbol", order_by="row")
        )
        return (
            data.select("row", "symbol", "ts_ns", "price")
            .with_columns(median=(lower / 2 + higher / 2).shift(1).over("symbol", order_by="row"))
            .with_columns(spread=spread)
            .with_columns(allowed=limit * pl.max_horizontal("spread", least))
            .filter(pl.col("spread").is_not_null(), (price - median).abs() > pl.col("allowed"))
            .select("row", "symbol", "ts_ns", "price", "median", "allowed")
        )

    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: OutlierParams, ctx: Context
    ) -> "DuckDBPyRelation":
        # As text, because DuckDB reads a plain 0.1 as a decimal number and not as a float.
        limit, floor = (f"'{value!r}'::DOUBLE" for value in (params.k * _SCALE, params.floor))
        return con.sql(f"""
            WITH judged AS (
                SELECT row, symbol, ts_ns, price, median(price) OVER past AS median,
                    mad(price) OVER past AS spread
                FROM {table}
                WINDOW past AS (
                    PARTITION BY symbol ORDER BY row
                    ROWS BETWEEN {params.window} PRECEDING AND 1 PRECEDING
                )
                QUALIFY count(*) OVER past >= {params.min_trades}
            )
            SELECT row, symbol, ts_ns, price, median,
                {limit} * greatest(spread, {floor} * abs(median)) AS allowed
            FROM judged
            WHERE abs(price - median) > allowed
        """)

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        price, median, allowed = (float(violation[name] or 0) for name in self.fields)
        return (
            f"price {price} is {abs(price - median):.10g} from the median {median} of the trades "
            f"before it, {allowed:.10g} is allowed"
        )


def _spreads(rows: pl.Series, window: int) -> pl.Series:
    """The MAD of the `window` prices before each unsettled row of one symbol."""
    price, median, unsettled = (rows.struct.field(name).to_numpy() for name in rows.struct.fields)
    spreads = np.full(len(price), np.nan)
    wanted = np.flatnonzero(unsettled)
    early, full = wanted[wanted < window], wanted[wanted >= window]
    size = max(1, _CELLS // window)
    with np.errstate(over="ignore"):  # Infinity is the right distance between the largest floats.
        for at in early:
            spreads[at] = _middle(np.abs(price[:at] - median[at]))
        for start in range(0, len(full), size):
            some = full[start : start + size]
            past = price[some[:, None] - np.arange(1, window + 1)]
            spreads[some] = _middle(np.abs(past - median[some, None]))
    return pl.Series(spreads, nan_to_null=True)


def _middle(values: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    """The median along the last axis, rounded as DuckDB does it. `np.median` can overflow."""
    count = values.shape[-1]
    lower, higher = (count - 1) // 2, count // 2
    ordered = np.partition(values, (lower, higher), axis=-1)
    middle: npt.NDArray[np.float64] = ordered[..., lower] / 2 + ordered[..., higher] / 2
    return middle


CHECKS = (OutlierPrints(),)
