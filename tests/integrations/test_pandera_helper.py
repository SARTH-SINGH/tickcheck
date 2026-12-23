"""Checks inside a Pandera schema, and what Pandera's own errors then say."""

import subprocess
import sys
import warnings
from pathlib import Path
from typing import Any

import polars as pl
import pytest

import tickcheck
from tickcheck.model import ConfigError

pa = pytest.importorskip("pandera.polars")

from pandera.errors import SchemaError, SchemaErrors, SchemaWarning  # noqa: E402

from tickcheck.integrations.pandera import schema_checks  # noqa: E402

BARS = pl.DataFrame(
    {
        "ts": [f"2026-03-09T{hour:02}:00:00Z" for hour in range(6)],
        "symbol": ["A", "A", "B", "A", "B", "A"],
        "open": [1.0] * 6,
        "high": [2.0, 0.5, 2.0, None, 2.0, 0.5],
        "low": [0.5, 0.5, 0.5, 3.0, 0.5, 0.5],
        "close": [1.0] * 6,
        # Row 1 breaks a rule and has a missing value as well.
        "volume": [1.0, None, None, 1.0, 1.0, 1.0],
    }
)


def schema(columns: Any = None, sessions: Any = None, **checks: Any) -> Any:
    config = {"kind": "bars", "sessions": sessions, "checks": checks}
    return pa.DataFrameSchema(columns, checks=schema_checks(config))


def cases(schema: Any, data: Any = BARS) -> list[tuple[str, int | None]]:
    """The check and the row of each failure case."""
    with pytest.raises(SchemaErrors) as failed:
        schema.validate(data, lazy=True)
    return failed.value.failure_cases.select("check", "index").rows()


def test_the_error_lists_the_bad_rows_and_no_others() -> None:
    bad = cases(schema(ohlc_consistency=None))

    assert bad == [("ohlc_consistency", 1), ("ohlc_consistency", 3), ("ohlc_consistency", 5)]
    report = tickcheck.run(BARS, {"kind": "bars", "checks": {"ohlc_consistency": None}})
    assert [sample.row for sample in report.results[0].samples] == [row for _, row in bad]


def test_all_rows_are_listed_not_just_a_sample() -> None:
    assert len(cases(schema(ohlc_consistency=None), pl.concat([BARS] * 50))) == 150


def test_good_bars_pass_and_come_back_unchanged() -> None:
    good = BARS[[0, 2, 4]]

    assert schema(ohlc_consistency=None, price_jump=None).validate(good).equals(good)
    assert schema(ohlc_consistency=None).validate(BARS.clear()).is_empty()


def test_without_lazy_the_first_failure_is_raised() -> None:
    with pytest.raises(SchemaError, match="ohlc_consistency") as failed:
        schema(ohlc_consistency=None).validate(BARS)

    assert failed.value.failure_cases.height == 3


def test_next_to_the_rules_of_the_schema() -> None:
    both = schema({"close": pa.Column(float, pa.Check.gt(1))}, ohlc_consistency=None)

    assert {check for check, _ in cases(both)} == {"greater_than(1)", "ohlc_consistency"}


@pytest.mark.parametrize("severity", ["warn", "info"])
def test_a_check_that_is_no_error_only_warns(severity: str) -> None:
    chosen = schema(ohlc_consistency={"severity": severity})

    with pytest.warns(SchemaWarning, match="ohlc_consistency"):
        assert chosen.validate(BARS, lazy=True).equals(BARS)


def test_a_missing_bar_has_no_row() -> None:
    late = BARS.with_columns(symbol=pl.lit("A"))[[0, 2, 4]]
    options = {"params": {"interval": "1h"}}

    assert cases(schema(sessions="24/7", missing_bars=options), late) == [("missing_bars", None)]
    whole = BARS.with_columns(symbol=pl.lit("A"))
    schema(sessions="24/7", missing_bars=options).validate(whole)


def test_other_column_names() -> None:
    config = {"kind": "bars", "columns": {"high": "top"}, "checks": {"ohlc_consistency": None}}
    renamed = pa.DataFrameSchema(checks=schema_checks(config))

    assert [row for _, row in cases(renamed, BARS.rename({"high": "top"}))] == [1, 3, 5]


def test_a_mistake_in_the_config_is_found_before_any_data() -> None:
    with pytest.raises(ConfigError, match="no checks"):
        schema()
    with pytest.raises(ConfigError, match="crossed_book: works on"):
        schema(crossed_book=None)
    with pytest.raises(ConfigError, match="threshold: "):
        schema(price_jump={"params": {"threshold": -1}})


@pytest.mark.parametrize("severity", ["error", "warn"])
def test_a_check_that_cannot_run_fails_and_says_why(severity: str) -> None:
    with pytest.raises(SchemaErrors, match="high") as failed:
        schema(ohlc_consistency={"severity": severity}).validate(BARS.drop("high"), lazy=True)
    assert "DataError" in str(failed.value)

    with pytest.raises(SchemaErrors, match=r"ConfigError.*checks\.missing_bars: .*sessions"):
        schema(missing_bars={"severity": severity}).validate(BARS, lazy=True)


def test_a_lazyframe_is_only_checked_when_pandera_is_told_to() -> None:
    from pandera.config import ValidationDepth, config_context

    chosen = schema(ohlc_consistency=None)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert isinstance(chosen.validate(BARS.lazy(), lazy=True), pl.LazyFrame)
    with config_context(validation_depth=ValidationDepth.SCHEMA_AND_DATA):
        assert [row for _, row in cases(chosen, BARS.lazy())] == [1, 3, 5]


def test_the_example_lists_the_bad_bar() -> None:
    script = Path(__file__).parents[2] / "examples" / "pandera_schema.py"

    done = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=120, check=False
    )

    assert done.returncode == 0, done.stderr
    (line,) = done.stdout.splitlines()
    assert line.startswith("ohlc_consistency failed in row 1: ")
