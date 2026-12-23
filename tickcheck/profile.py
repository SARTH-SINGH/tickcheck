"""Suggests a config for data that nobody has described yet.

The limits come from the data itself: a multiple of its high values, without the highest 1 %.
Errors are rare, so they end up in that 1 % and hardly move the limit, however large they are. The
maximum or the standard deviation would follow them.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, TypeAlias

import polars as pl
import yaml

from tickcheck import __version__
from tickcheck.checks import broken_plugins, registry
from tickcheck.checks.base import AnyCheck, Context
from tickcheck.config import CheckConfig, Config, load_config
from tickcheck.model import COLUMNS, KINDS, OPTIONAL, ConfigError, DataError, Kind
from tickcheck.normalize import Data, column_names
from tickcheck.params import CheckParams, format_duration
from tickcheck.report import CheckResult, visible
from tickcheck.runner import InPolars, judge, open_polars

HIGH: Final = (0.95, 0.99)
"""High values are those between these shares of the data. Their average is used and not one value,
because prices move in whole ticks: a single percentile would jump from one step to the next."""

MARGIN: Final = 5
"""A suggested limit is this many times the average high value."""

ENOUGH: Final = 1000
"""With fewer values, a handful of errors would reach into the last 1 %."""

COMMON: Final = 0.01
"""A check that finds more than this share of the rows only warns. It may be how this data is."""

_PLAUSIBLE: Final = (631_152_000 * 10**9, 4_102_444_800 * 10**9)  # 1990 to 2100

Measure: TypeAlias = Callable[[pl.LazyFrame, Context, Mapping[str, Any]], pl.LazyFrame]
"""One column of values that the check compares with its limit, nulls allowed. The mapping has the
defaults of the check's other parameters."""


# ---------------------------------------------------------------- what the limits are about


def gaps(data: pl.LazyFrame, ctx: Context, _: Mapping[str, Any]) -> pl.LazyFrame:
    """Nanoseconds since the symbol's previous row, only counting open market if that is known."""
    times = data.filter(pl.col("ts_ns").is_not_null())
    clock = "ts_ns"
    if ctx.sessions is not None:
        times, clock = ctx.sessions.join_polars(times), "open_time_ns"
    gap = pl.col(clock).diff().over("symbol")
    return times.select(value=pl.when(gap >= 0).then(gap))


def distances(data: pl.LazyFrame, _: Context, defaults: Mapping[str, Any]) -> pl.LazyFrame:
    """How far a trade is from the median before it, in units of their usual spread."""
    window, floor = defaults.get("window", 50), defaults.get("floor", 0.0)
    known = data.filter(pl.col("price") > 0).with_columns(at=pl.int_range(pl.len()).over("symbol"))
    middle = pl.col("price").median()
    before = (
        known.sort("symbol", "at")
        .rolling("at", period=f"{window}i", closed="left", group_by="symbol")
        .agg(
            middle=middle,
            spread=(pl.col("price") - middle).abs().median(),
            seen=pl.len(),
        )
    )
    joined = known.join(before, on=["symbol", "at"], how="left")
    unit = 1.4826 * pl.max_horizontal("spread", floor * pl.col("middle"))
    distance = (pl.col("price") - pl.col("middle")).abs() / unit
    return joined.select(value=pl.when(unit > 0, pl.col("seen") == window).then(distance))


def moves(data: pl.LazyFrame, _: Context, __: Mapping[str, Any]) -> pl.LazyFrame:
    """The move from the close before, as a logarithm without its sign."""
    known = data.filter(pl.col("close") > 0)
    return known.select(
        value=(pl.col("close") / pl.col("close").shift(1).over("symbol")).log().abs()
    )


LIMITS: Final[Mapping[str, tuple[str, Measure, Callable[[float], object]]]] = {
    "stale_quotes": ("max_gap", gaps, lambda ns: format_duration(int(ns))),
    "outlier_prints": ("k", distances, float),
    "price_jump": ("threshold", moves, float),
}
"""For each check with a limit that depends on the data: the parameter, what to measure, and how to
write the limit in a config."""


def limit(values: pl.LazyFrame) -> float | None:
    """The suggested limit for these values, or nothing when they can't tell."""
    known = values.collect()["value"].drop_nulls().sort()
    start, end = (int(share * len(known)) for share in HIGH)
    high = known[start:end].mean()
    if len(known) < ENOUGH or not isinstance(high, float) or high == 0:
        return None
    return float(f"{MARGIN * high:.3g}")


# ---------------------------------------------------------------- the suggestion


@dataclass(frozen=True)
class Suggestion:
    """A config, with the reasons for what is in it and what isn't."""

    config: Config
    about: str
    """What was measured."""
    reasons: Mapping[str, tuple[str, ...]]
    """For every check in the config."""
    left_out: Mapping[str, str]
    """The checks that can't work on this data, and why."""

    def to_yaml(self) -> str:
        """The config as a file for `tickcheck run`, with the reasons as comments."""
        whole = self.config.model_dump(mode="json", exclude_defaults=True)
        checks = whole.pop("checks", {})
        lines = [
            f"# Suggested by tickcheck {__version__} from {self.about}.",
            "# The suggestions describe this data, good or bad. Read them before you rely on them.",
            *_dump(whole),
            "checks:",
        ]
        for name, options in checks.items():
            lines += [f"  # {visible(reason)}" for reason in self.reasons[name]]
            lines += [f"  {line}" for line in _dump({name: options or None})]
        if self.left_out:
            lines.append("# Left out:")
            lines += [f"#   {name}: {visible(why)}" for name, why in self.left_out.items()]
        return "\n".join(lines) + "\n"


def _dump(values: Mapping[str, object]) -> list[str]:
    text = yaml.safe_dump(dict(values), sort_keys=False, allow_unicode=True) if values else ""
    return text.replace(": null\n", ":\n").splitlines()


def suggest(data: Data, config: Config | Mapping[str, Any] | None = None) -> Suggestion:
    """A config for `data`, with every check that works on it.

    `config` says what is already known, such as `columns` or `sessions`. Its checks are ignored.
    Without a `kind` or a `ts_unit`, they are worked out from the data where that is possible.
    """
    known = config.model_dump(exclude_unset=True) if isinstance(config, Config) else config or {}
    known = {name: value for name, value in known.items() if name != "checks"}
    if "kind" not in known:
        known["kind"] = _guess_kind(data, known.get("columns", {}))
    opened, settled = _open(data, load_config(known))
    checks, reasons, left_out = {}, {}, broken_plugins()
    for name, check in registry().items():
        if settled.kind not in check.kinds:
            continue
        params, why = _params(check, opened)
        problem = check.problem(params, opened.ctx)
        if problem is not None:
            left_out[name] = problem
            continue
        result = judge(opened, check, params, "error")
        if result.status in ("skipped", "error"):
            left_out[name] = result.outcome
            continue
        common = result.violations > COMMON * result.rows_checked
        checks[name] = CheckConfig(
            severity="warn" if common else "error",
            params=params.model_dump(mode="json", exclude_unset=True),
        )
        reasons[name] = (*why, *_finding(result, common))
    if not checks:
        raise DataError("no check can judge this data")
    return Suggestion(
        config=settled.model_copy(update={"checks": checks}),
        about=f"{settled.kind}, {opened.info.rows:,} rows",
        reasons=reasons,
        left_out=left_out,
    )


def _params(check: AnyCheck, opened: InPolars) -> tuple[CheckParams, tuple[str, ...]]:
    if check.name not in LIMITS:
        return check.Params(), ()
    parameter, measure, write = LIMITS[check.name]
    found = limit(measure(opened.frame, opened.ctx, check.Params().model_dump()))
    if found is None:
        return check.Params(), (
            f"The data doesn't show what {parameter} should be. It's a default",
        )
    params = check.Params.model_validate({parameter: write(found)})
    return params, (f"{parameter} is {MARGIN} times the usual high values of this data",)


def _finding(result: CheckResult, common: bool) -> tuple[str, ...]:
    if not result.violations:
        return ()
    if common:
        return (f"Finds {result.outcome}. That is common here, so it only warns",)
    return (f"Finds {result.outcome}",)


# ---------------------------------------------------------------- what the data is


def _guess_kind(data: Data, columns: Mapping[str, str]) -> Kind:
    there = column_names(data)
    fitting = [
        kind
        for kind in KINDS
        if all(
            columns.get(name, name) in there
            for name in ("ts", "symbol", *COLUMNS[kind])
            if name not in OPTIONAL[kind]
        )
    ]
    if columns.get("trade_id", "trade_id") in there and "trades" in fitting:
        return "trades"  # A book can have every other column of trades.
    if len(fitting) == 1:
        return fitting[0]
    if fitting:
        raise ConfigError(f"the data could be {' or '.join(fitting)}. Say which with kind")
    raise ConfigError(
        f"no kind of data has these columns: {', '.join(there)}. Give kind, and columns if they "
        "have other names"
    )


def _open(data: Data, config: Config) -> tuple[InPolars, Config]:
    """Open the data. If its times are whole numbers of an unknown unit, find the unit."""
    try:
        return open_polars(data, config), config
    except DataError:
        if config.ts_unit is not None:
            raise
        for unit in ("ns", "us", "ms", "s"):
            guess = config.model_copy(update={"ts_unit": unit})
            try:
                opened = open_polars(data, guess)
            except DataError:
                continue
            middle = opened.frame.select(pl.col("ts_ns").median()).collect().item()
            if middle is not None and _PLAUSIBLE[0] <= middle < _PLAUSIBLE[1]:
                return opened, guess
        raise
