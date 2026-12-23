"""Configs as Dagster asset checks, in real runs."""

import subprocess
import sys
from pathlib import Path
from typing import Any

import polars as pl
import pytest

import tickcheck
from tickcheck.checks import get_check
from tickcheck.model import ConfigError

dg = pytest.importorskip("dagster")

from tickcheck.integrations.dagster import asset_checks, check_results  # noqa: E402

QUIET = {"loggers": {"console": {"config": {"log_level": "CRITICAL"}}}}
TRADES = pl.DataFrame(
    {
        "ts": [f"2026-03-09T13:30:{second:02}Z" for second in range(30)],
        "symbol": ["A\x1b[2J"] * 30,
        "price": [1.0] * 5 + [0.0] * 25,
        "size": [1.0] * 30,
    }
)
CHECKS: dict[str, Any] = {"nonpositive_values": None, "monotonic_timestamps": None}


def config(**checks: Any) -> dict[str, Any]:
    return {"kind": "trades", "checks": checks or CHECKS}


@dg.asset
def trades() -> pl.DataFrame:
    return TRADES


def outcomes(*definitions: Any, **options: Any) -> dict[str, Any]:
    """Each check's evaluation after everything ran."""
    done = dg.materialize(definitions, run_config=QUIET, **options)
    return {found.check_name: found for found in done.get_asset_check_evaluations()}


@pytest.mark.parametrize("backend", ["polars", "duckdb"])
def test_each_check_has_its_own_result_with_counts(backend: Any) -> None:
    found = outcomes(trades, asset_checks(trades, config(), backend=backend))

    assert set(found) == set(CHECKS)
    good, bad = found["monotonic_timestamps"], found["nonpositive_values"]
    assert (good.passed, good.asset_key) == (True, trades.key)
    assert (bad.passed, bad.severity) == (False, dg.AssetCheckSeverity.ERROR)
    assert bad.description == "25 violations in 30 rows"
    values = {name: entry.value for name, entry in bad.metadata.items()}
    assert values.pop("params") == {"columns": None}
    samples = values.pop("samples").records
    assert values == {
        "status": "fail",
        "severity": "error",
        "violations": 25,
        "rows_checked": 30,
        "rows_skipped": 0,
        "backend": backend,
    }
    # The report has no more than 20, and a symbol can't clear a terminal.
    assert len(samples) == 20
    assert samples[0].data == {
        "row": 5,
        "symbol": "A\\x1b[2J",
        "time": "2026-03-09T13:30:05.000000000Z",
        "message": "price is 0.0",
    }


@pytest.mark.parametrize(
    ("severity", "expected"), [("error", "ERROR"), ("warn", "WARN"), ("info", "WARN")]
)
def test_severity_decides_what_a_blocking_check_stops(severity: str, expected: str) -> None:
    @dg.asset(deps=[trades])
    def later() -> int:
        return 1

    chosen = config(nonpositive_values={"severity": severity})
    checks = asset_checks(trades, chosen, blocking=True)
    done = dg.materialize([trades, later, checks], run_config=QUIET, raise_on_error=False)

    (found,) = done.get_asset_check_evaluations()
    assert (found.passed, found.severity.value) == (False, expected)
    assert found.metadata["severity"].value == severity
    assert done.success == (severity != "error")
    assert bool(done.asset_materializations_for_node("later")) == (severity != "error")


def test_without_blocking_later_assets_still_run() -> None:
    @dg.asset(deps=[trades])
    def later() -> int:
        return 1

    done = dg.materialize([trades, later, asset_checks(trades, config())], run_config=QUIET)

    assert done.asset_materializations_for_node("later")


def test_an_asset_that_writes_a_file(tmp_path: Path) -> None:
    path = tmp_path / "trades.parquet"

    @dg.asset(key=["market-data", "trades"])
    def file() -> None:
        TRADES.write_parquet(path)

    checks = asset_checks(file, config(), load=lambda: path)

    assert checks.node_def.name == "tickcheck_market_data_trades"
    # The file isn't there until the asset has run.
    found = outcomes(file, checks)
    assert found["nonpositive_values"].metadata["violations"].value == 25


def test_one_check_alone() -> None:
    checks = asset_checks(trades, config())
    one = dg.AssetSelection.checks(dg.AssetCheckKey(trades.key, "monotonic_timestamps"))
    asset = dg.AssetSelection.assets(trades).without_checks()

    assert set(outcomes(trades, checks, selection=asset | one)) == {"monotonic_timestamps"}


def test_two_configs_for_one_asset() -> None:
    first = asset_checks(trades, config(nonpositive_values=None))
    second = asset_checks(trades, config(monotonic_timestamps=None), name="order")

    assert set(outcomes(trades, first, second)) == set(CHECKS)


def test_a_mistake_in_the_config_is_found_before_anything_runs() -> None:
    with pytest.raises(ConfigError, match="no checks"):
        asset_checks(trades, {"kind": "trades"})
    with pytest.raises(ConfigError, match="missing_bars: works on bars"):
        asset_checks(trades, config(missing_bars=None))
    with pytest.raises(ConfigError, match="k: "):
        asset_checks(trades, config(outlier_prints={"params": {"k": -1}}))


def test_a_skipped_check_passes_and_a_broken_one_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_: object) -> object:
        raise RuntimeError("no\x1bgood")

    monkeypatch.setattr(type(get_check("nonpositive_values")), "polars", broken)
    # There is no sequence number in the data.
    chosen = config(nonpositive_values={"severity": "info"}, sequence_gaps=None)
    broke, skipped = check_results(tickcheck.run(TRADES, chosen))

    assert (skipped.passed, skipped.metadata["status"].value) == (True, "skipped")
    assert skipped.description == "none of 30 rows could be judged"
    assert (broke.passed, broke.severity) == (False, dg.AssetCheckSeverity.ERROR)
    assert broke.description == "could not finish: RuntimeError: no\\x1bgood"


def test_the_description_is_the_first_paragraph_of_the_definition() -> None:
    (spec,) = asset_checks(trades, config(nonpositive_values=None)).check_specs

    definition = type(get_check("nonpositive_values")).__doc__ or ""
    assert spec.description
    assert definition.startswith(spec.description.split("\n")[0])


def test_the_example_shows_a_failed_and_a_passed_check() -> None:
    script = Path(__file__).parents[2] / "examples" / "dagster_asset_check.py"

    done = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=120, check=False
    )

    assert done.returncode == 0, done.stderr
    assert sorted(done.stdout.splitlines()) == [
        "monotonic_timestamps passed: 3 rows",
        "nonpositive_values failed: 1 violation in 3 rows",
    ]
