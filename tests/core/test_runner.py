"""The runner counts, sorts, samples and reports the same way for every check."""

import sys
from collections.abc import Mapping
from typing import Any, ClassVar

import polars as pl
import pytest

import tickcheck
from tickcheck import ConfigError, checks
from tickcheck.checks.base import Check, Context, Rows
from tickcheck.model import Backend, Kind, Scalar
from tickcheck.params import CheckParams
from tickcheck.report import MAX_SAMPLES

BACKENDS: tuple[Backend, ...] = ("polars", "duckdb")


def trades(rows: int, price: Any = 1.0) -> pl.DataFrame:
    return pl.DataFrame({"ts": range(rows)}).with_columns(
        symbol=pl.lit("A"), price=pl.lit(price, pl.Float64), size=1.0
    )


def run(data: Any, backend: Backend, **options: Any) -> tickcheck.CheckResult:
    config = {"kind": "trades", "ts_unit": "ns", "checks": {"nonpositive_values": options}}
    return tickcheck.run(data, config, backend=backend).results[0]


@pytest.mark.parametrize("backend", BACKENDS)
def test_statuses(backend: Backend) -> None:
    assert run(trades(3), backend).status == "pass"
    failed = run(trades(3, -1.0), backend, severity="warn")
    assert (failed.status, failed.severity, failed.violations) == ("fail", "warn", 3)
    skipped = run(trades(3, None).with_columns(size=pl.lit(None, pl.Float64)), backend)
    assert (skipped.status, skipped.rows_checked, skipped.rows_skipped) == ("skipped", 0, 3)
    assert run(trades(0), backend).status == "skipped"


@pytest.mark.parametrize("backend", BACKENDS)
def test_samples_are_the_first_rows_and_capped(backend: Backend) -> None:
    got = run(trades(5_000, -1.0), backend)
    assert got.violations == 5_000
    assert [sample.row for sample in got.samples] == list(range(MAX_SAMPLES))
    assert got.samples[0].message == "price is -1.0"


@pytest.mark.parametrize("backend", BACKENDS)
def test_report_facts(backend: Backend) -> None:
    config = {"kind": "trades", "ts_unit": "s", "checks": {"nonpositive_values": None}}
    report = tickcheck.run(trades(3), config, backend=backend)
    assert (report.backend, report.kind, report.rows, report.symbols) == (backend, "trades", 3, 1)
    assert report.first_ts == "1970-01-01T00:00:00.000000000Z"
    assert report.last_ts == "1970-01-01T00:00:02.000000000Z"
    assert report.tickcheck_version == tickcheck.__version__
    assert report.summary.ok


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({"kind": "trades"}, "no checks"),
        ({"kind": "trades", "checks": {"nonpositive_value": None}}, "'nonpositive_values'"),
        (
            {"kind": "trades", "checks": {"nonpositive_values": {"params": {"colums": []}}}},
            "checks.nonpositive_values.params: unknown key 'colums'",
        ),
        (
            {"kind": "trades", "checks": {"nonpositive_values": {"params": {"columns": ["bid"]}}}},
            "checks.nonpositive_values: 'bid'",
        ),
    ],
)
def test_config_mistakes_stop_the_run(config: dict[str, Any], expected: str) -> None:
    with pytest.raises(ConfigError) as caught:
        tickcheck.run(trades(1), {"ts_unit": "ns", **config})
    assert expected in str(caught.value)


def test_an_unknown_backend_is_named() -> None:
    with pytest.raises(ConfigError, match="spark"):
        run(trades(1), "spark")  # type: ignore[arg-type]


def test_duckdb_missing_says_what_to_install(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "duckdb", None)
    with pytest.raises(ConfigError, match=r"tickcheck\[duckdb\]"):
        run(trades(1), "duckdb")


class Broken(Check[CheckParams]):
    """Needs a size, and then misbehaves in the way it is told to."""

    name = "broken"
    kinds: ClassVar[frozenset[Kind]] = frozenset({"trades"})
    fields: ClassVar[Mapping[str, pl.DataType]] = {"extra": pl.Int64()}
    Params = CheckParams

    def __init__(self, sql: str) -> None:
        self.sql = sql
        self.seen: list[int] = []

    def needs(self, params: CheckParams, ctx: Context) -> tuple[str, ...]:  # noqa: ARG002
        return ("size",)

    def lookback(self, params: CheckParams) -> Rows:  # noqa: ARG002
        return Rows(0)

    def polars(self, data: pl.LazyFrame, params: CheckParams, ctx: Context) -> pl.LazyFrame:  # noqa: ARG002
        self.seen = data.select("row").collect()["row"].to_list()
        return pl.SQLContext(t=data).execute(self.sql.format(table="t"))

    def duckdb(self, con: Any, table: str, params: CheckParams, ctx: Context) -> Any:  # noqa: ARG002
        self.seen = [row for (row,) in con.execute(f"SELECT row FROM {table}").fetchall()]
        return con.sql(self.sql.format(table=table))

    def describe(self, violation: Mapping[str, Scalar]) -> str:
        return str(violation["extra"])


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT nope FROM {table}", "nope"),
        ("SELECT row, symbol, ts_ns FROM {table}", "returned the columns"),
        ("SELECT row, symbol, ts_ns, price AS extra FROM {table}", "returned the columns"),
    ],
)
def test_a_check_that_breaks_is_reported_and_the_others_run(
    monkeypatch: pytest.MonkeyPatch, backend: Backend, sql: str, expected: str
) -> None:
    both = {"broken": Broken(sql), **checks.registry()}
    monkeypatch.setattr(checks, "registry", lambda: both)
    config = {
        "kind": "trades",
        "ts_unit": "ns",
        "checks": {"broken": {"severity": "info"}, "nonpositive_values": None},
    }
    report = tickcheck.run(trades(2), config, backend=backend)
    assert [result.status for result in report.results] == ["error", "pass"]
    assert expected in (report.results[0].error or "")
    assert not report.summary.ok


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_check_only_sees_rows_it_can_judge(
    monkeypatch: pytest.MonkeyPatch, backend: Backend
) -> None:
    check = Broken("SELECT row, symbol, ts_ns, row AS extra FROM {table} ORDER BY row DESC")
    monkeypatch.setattr(checks, "registry", lambda: {"broken": check})
    data = trades(4).with_columns(size=pl.Series([1.0, None, float("nan"), 2.0]))
    config = {"kind": "trades", "ts_unit": "ns", "checks": {"broken": None}}
    got = tickcheck.run(data, config, backend=backend).results[0]
    assert sorted(check.seen) == [0, 3]
    assert (got.rows_checked, got.rows_skipped) == (2, 2)
    assert [sample.row for sample in got.samples] == [0, 3]
