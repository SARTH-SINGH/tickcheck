"""Runs a config as Dagster asset checks, one for each check in it."""

import inspect
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

try:
    import dagster as dg
except ImportError as error:
    raise ImportError(
        "tickcheck.integrations.dagster needs Dagster: pip install 'tickcheck[dagster]'"
    ) from error

from tickcheck.config import Config, load_config
from tickcheck.model import Backend, ConfigError
from tickcheck.normalize import Data
from tickcheck.report import CheckResult, Report, visible
from tickcheck.runner import plan_check, run

_SAMPLE_COLUMNS = dg.TableSchema(
    [
        dg.TableColumn("row", "int"),
        dg.TableColumn("symbol"),
        dg.TableColumn("time"),
        dg.TableColumn("message"),
    ]
)


def asset_checks(
    asset: dg.AssetsDefinition | dg.AssetKey | str | Sequence[str],
    config: Config | Mapping[str, Any] | str | Path,
    *,
    load: Callable[[], Data] | None = None,
    backend: Backend = "polars",
    blocking: bool = False,
    name: str | None = None,
) -> dg.AssetChecksDefinition:
    """One Dagster asset check for each check in `config`, which all run in one step.

    They get the value of the asset as Dagster loads it. When the asset returns nothing, for
    example because it writes a file, give a `load` that returns the data or its path.

    With `blocking`, assets further down don't run when a check of severity `error` failed. `name`
    is the name of the step, for when an asset has more than one config.

    Raises `ConfigError` right away when the config has a mistake in it.
    """
    config = load_config(config)
    if not config.checks:
        raise ConfigError("the config has no checks")
    specs = []
    for check_name, options in config.checks.items():
        check, _ = plan_check(check_name, options.params, config.kind)
        about = inspect.cleandoc(type(check).__doc__ or "").split("\n\n")[0]
        specs.append(
            dg.AssetCheckSpec(check_name, asset=asset, description=about, blocking=blocking)
        )
    key = specs[0].asset_key

    # Dagster loads the asset as the type written here, so `Any` leaves the choice to it.
    def results(context: dg.AssetCheckExecutionContext, data: Any) -> Iterator[dg.AssetCheckResult]:
        chosen = {key.name for key in context.selected_asset_check_keys}
        checks = {name: options for name, options in config.checks.items() if name in chosen}
        report = run(data, config.model_copy(update={"checks": checks}), backend=backend)
        yield from check_results(report)

    define = dg.multi_asset_check(
        name=name or re.sub(r"\W", "_", "_".join(["tickcheck", *key.path]), flags=re.ASCII),
        specs=specs,
        can_subset=True,
        ins=None if load else {"data": dg.AssetIn(key)},
    )
    if load is None:
        return define(results)

    def load_first(context: dg.AssetCheckExecutionContext) -> Iterator[dg.AssetCheckResult]:
        yield from results(context, load())

    return define(load_first)


def check_results(report: Report) -> list[dg.AssetCheckResult]:
    """Each result of a report for Dagster, to return from an asset check you write yourself."""
    return [_result(report, result) for result in report.results]


def _result(report: Report, result: CheckResult) -> dg.AssetCheckResult:
    broke = result.status == "error"
    metadata: dict[str, Any] = {
        "status": result.status,
        "severity": result.severity,
        "violations": result.violations,
        "rows_checked": result.rows_checked,
        "rows_skipped": result.rows_skipped,
        "params": result.params,
        "backend": report.backend,
    }
    if result.samples:
        records = []
        for sample in result.samples:
            _, symbol, time = sample.place
            cells = {"symbol": symbol, "time": time, "message": sample.message}
            shown = {column: visible(text) for column, text in cells.items()}
            records.append(dg.TableRecord({"row": sample.row, **shown}))
        metadata["samples"] = dg.MetadataValue.table(records, schema=_SAMPLE_COLUMNS)
    return dg.AssetCheckResult(
        check_name=result.check,
        passed=result.status in ("pass", "skipped"),
        # Dagster has no level below WARN. A check that broke makes a report not ok, whatever its
        # severity, so it is an error here as well.
        severity=dg.AssetCheckSeverity.ERROR
        if broke or result.severity == "error"
        else dg.AssetCheckSeverity.WARN,
        description=visible(result.outcome),
        metadata=metadata,
    )
