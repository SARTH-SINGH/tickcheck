"""Runs checks on one engine and builds the report.

Both engines only return violations. Everything after that is here, once, so that it can't
differ between them.
"""

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, get_args

import polars as pl
from pydantic import ValidationError

from tickcheck import __version__
from tickcheck.checks import get_check
from tickcheck.checks.base import AnyCheck, Context
from tickcheck.config import Config, explain, load_config
from tickcheck.model import (
    Backend,
    ConfigError,
    Kind,
    Severity,
    format_ts,
)
from tickcheck.normalize import Data, DataInfo, normalize_duckdb, normalize_polars
from tickcheck.params import CheckParams
from tickcheck.report import MAX_SAMPLES, CheckResult, Report, Sample, Summary
from tickcheck.sessions import SessionTable

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection

_TABLE: Final = "tickcheck_data"
_CHECKABLE: Final = "tickcheck_checkable"
_ALWAYS: Final[Mapping[str, pl.DataType]] = {
    "row": pl.Int64(),
    "symbol": pl.String(),
    "ts_ns": pl.Int64(),
}


@dataclass(frozen=True)
class Found:
    """What one check found. `violations` is sorted."""

    violations: pl.DataFrame
    rows_checked: int


def run(
    data: Data, config: Config | Mapping[str, Any] | str | Path, *, backend: Backend = "polars"
) -> Report:
    """Run every check in `config` on `data`.

    Raises `ConfigError` or `DataError` when that isn't possible. A check that breaks on the way
    has the status `error` in the report, and the others still run.
    """
    config, planned = plan(config)
    with open_data(data, config, backend) as opened:
        for check, params, _ in planned:
            opened.refuse_problems(check, params)
        results = tuple(judge(opened, *plan) for plan in planned)
        info = opened.info
    return build_report(config.kind, backend, info, results)


def build_report(
    kind: Kind, backend: Backend, info: DataInfo, results: tuple[CheckResult, ...]
) -> Report:
    return Report(
        tickcheck_version=__version__,
        kind=kind,
        backend=backend,
        rows=info.rows,
        symbols=info.symbols,
        first_ts=None if info.first_ts_ns is None else format_ts(info.first_ts_ns),
        last_ts=None if info.last_ts_ns is None else format_ts(info.last_ts_ns),
        results=results,
        summary=Summary.of(results),
    )


def plan(
    config: Config | Mapping[str, Any] | str | Path,
) -> tuple[Config, list[tuple[AnyCheck, CheckParams, Severity]]]:
    """The config, and its checks with their validated parameters."""
    config = load_config(config)
    if not config.checks:
        raise ConfigError("the config has no checks")
    return config, [
        (*plan_check(name, options.params, config.kind), options.severity)
        for name, options in config.checks.items()
    ]


def plan_check(name: str, params: Mapping[str, Any], kind: Kind) -> tuple[AnyCheck, CheckParams]:
    """The check called `name` and its validated parameters."""
    check = get_check(name)
    if kind not in check.kinds:
        raise ConfigError(f"checks.{name}: works on {', '.join(sorted(check.kinds))}, not {kind}")
    try:
        return check, check.Params.model_validate(params)
    except ValidationError as error:
        lines = (f"checks.{name}.params: {line}" for line in explain(error, model=check.Params))
        raise ConfigError("\n".join(lines)) from error


@contextmanager
def open_data(data: Data, config: Config, backend: Backend) -> Iterator["OpenData"]:
    """Normalize `data` for one engine, ready for any number of checks."""
    if backend == "polars":
        yield open_polars(data, config)
        return
    with connect(backend) as con:
        info = normalize_duckdb(con, data, config, _TABLE)
        ctx = context(config, info)
        if ctx.sessions is not None:
            ctx.sessions.create_in(con)
        yield _InDuckDB(info, ctx, con)


def connect(backend: str) -> "DuckDBPyConnection":
    if backend != "duckdb":
        raise ConfigError(f"there is no backend {backend!r}, only {', '.join(get_args(Backend))}")
    try:
        import duckdb
        import pyarrow  # type: ignore[import-untyped]  # noqa: F401 (DuckDB needs it)
    except ImportError as error:
        raise ConfigError(
            "the duckdb backend needs more packages: pip install 'tickcheck[duckdb]'"
        ) from error
    # Without the setting, a wrong table name in SQL could match a Python variable.
    return duckdb.connect(config={"python_enable_replacements": False})


def open_polars(data: Data, config: Config) -> "InPolars":
    """`open_data` for Polars, which has nothing to close."""
    frame, info = normalize_polars(data, config)
    return InPolars(info, context(config, info), frame)


def context(config: Config, info: DataInfo) -> Context:
    sessions = None
    if config.sessions is not None:
        ends = info.first_ts_ns or 0, info.last_ts_ns or 0
        sessions = SessionTable.build(config.sessions, *ends)
    return Context(config.kind, info.ts_unit, sessions)


class Engine:
    """Runs checks on one normalized table after another."""

    def __init__(self, backend: Backend) -> None:
        self._con = None if backend == "polars" else connect(backend)
        self._sessions: SessionTable | None = None

    def find(self, rows: pl.DataFrame, check: AnyCheck, params: CheckParams, ctx: Context) -> Found:
        info = DataInfo(ctx.ts_unit, rows.height, 0, None, None)
        if self._con is None:
            return InPolars(info, ctx, rows.lazy()).find(check, params)
        if ctx.sessions is not None and ctx.sessions is not self._sessions:
            ctx.sessions.create_in(self._con)
            self._sessions = ctx.sessions
        self._con.register(_TABLE, rows)
        try:
            return _InDuckDB(info, ctx, self._con).find(check, params)
        finally:
            self._con.unregister(_TABLE)


def refuse_problems(check: AnyCheck, params: CheckParams, ctx: Context) -> None:
    problem = check.problem(params, ctx)
    if problem is not None:
        raise ConfigError(f"checks.{check.name}: {problem}")


def no_violations(check: AnyCheck) -> pl.DataFrame:
    return pl.DataFrame(schema={**_ALWAYS, **check.fields})


def in_order(violations: pl.DataFrame) -> pl.DataFrame:
    return violations.sort(violations.columns, nulls_last=True)


def can_judge(every: tuple[str, ...], some: tuple[str, ...]) -> pl.Expr:
    """Whether a row has the values that `needs` and `needs_any` ask for."""
    rule = pl.all_horizontal(pl.lit(True), *(pl.col(c).is_not_null() for c in every))
    return rule & pl.any_horizontal(pl.col(c).is_not_null() for c in some) if some else rule


class OpenData(ABC):
    """Normalized data in one engine."""

    def __init__(self, info: DataInfo, ctx: Context) -> None:
        self.info = info
        self.ctx = ctx

    def refuse_problems(self, check: AnyCheck, params: CheckParams) -> None:
        """Raise `ConfigError` when the check can't work on this data."""
        refuse_problems(check, params, self.ctx)

    def find(self, check: AnyCheck, params: CheckParams) -> Found:
        """The violations of one check, in a fixed order."""
        needs = check.needs(params, self.ctx), check.needs_any(params, self.ctx)
        checked = self._keep(*needs) if any(needs) else self.info.rows
        nothing = no_violations(check)
        columns = dict(nothing.schema)
        if checked == 0:
            return Found(nothing, 0)
        violations = self._violations(check, params, filtered=checked != self.info.rows)
        if dict(violations.schema) != columns or violations.columns != list(columns):
            got = dict(violations.schema)
            raise TypeError(f"{check.name} returned the columns {got} instead of {columns}")
        return Found(in_order(violations), checked)

    @abstractmethod
    def _keep(self, every: tuple[str, ...], some: tuple[str, ...]) -> int:
        """Choose the rows a check can judge, and count them."""

    @abstractmethod
    def _violations(self, check: AnyCheck, params: CheckParams, filtered: bool) -> pl.DataFrame:
        """Run the check, on the rows chosen last if `filtered`."""


class InPolars(OpenData):
    """Normalized data as a LazyFrame."""

    def __init__(self, info: DataInfo, ctx: Context, frame: pl.LazyFrame) -> None:
        super().__init__(info, ctx)
        self.frame = self._kept = frame

    def _keep(self, every: tuple[str, ...], some: tuple[str, ...]) -> int:
        self._kept = self.frame.filter(can_judge(every, some))
        return int(self._kept.select(pl.len()).collect().item())

    def _violations(self, check: AnyCheck, params: CheckParams, filtered: bool) -> pl.DataFrame:
        frame = self._kept if filtered else self.frame
        return check.polars(frame, params, self.ctx).collect()


class _InDuckDB(OpenData):
    def __init__(self, info: DataInfo, ctx: Context, con: "DuckDBPyConnection") -> None:
        super().__init__(info, ctx)
        self._con = con

    def _keep(self, every: tuple[str, ...], some: tuple[str, ...]) -> int:
        rules = [f"{column} IS NOT NULL" for column in every]
        if some:
            rules.append(f"coalesce({', '.join(f'{c} IS NOT NULL OR NULL' for c in some)}, false)")
        self._con.execute(
            f"CREATE OR REPLACE VIEW {_CHECKABLE} AS "
            f"SELECT * FROM {_TABLE} WHERE {' AND '.join(rules)}"
        )
        return int(self._con.execute(f"SELECT count(*) FROM {_CHECKABLE}").fetchall()[0][0])

    def _violations(self, check: AnyCheck, params: CheckParams, filtered: bool) -> pl.DataFrame:
        table = _CHECKABLE if filtered else _TABLE
        violations: pl.DataFrame = check.duckdb(self._con, table, params, self.ctx).pl()
        return violations


def judge(
    opened: OpenData, check: AnyCheck, params: CheckParams, severity: Severity
) -> CheckResult:
    """Run one check. If it breaks, that is its result."""
    return result_of(lambda: opened.find(check, params), opened.info.rows, check, params, severity)


def result_of(
    find: Callable[[], Found], rows: int, check: AnyCheck, params: CheckParams, severity: Severity
) -> CheckResult:
    """The result of a check on `rows` rows, from what `find` returns or raises."""
    shown = params.model_dump(mode="json")
    try:
        found = find()
        samples = tuple(
            _sample(check, row) for row in found.violations.head(MAX_SAMPLES).rows(named=True)
        )
    except ConfigError:
        raise
    except Exception as error:
        return CheckResult(
            check=check.name,
            status="error",
            severity=severity,
            params=shown,
            rows_checked=0,
            rows_skipped=0,
            violations=0,
            samples=(),
            error=f"{type(error).__name__}: {error}",
        )
    count = found.violations.height
    return CheckResult(
        check=check.name,
        status="skipped" if found.rows_checked == 0 else "fail" if count else "pass",
        severity=severity,
        params=shown,
        rows_checked=found.rows_checked,
        rows_skipped=rows - found.rows_checked,
        violations=count,
        samples=samples,
    )


def _sample(check: AnyCheck, row: dict[str, Any]) -> Sample:
    fields = {name: row[name] for name in check.fields}
    return Sample(
        row=row["row"],
        symbol=row["symbol"],
        ts_ns=row["ts_ns"],
        fields=fields,
        message=check.describe(row),
    )
