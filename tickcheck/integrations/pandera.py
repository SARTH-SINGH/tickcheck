"""Checks for a Pandera schema of Polars data."""

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import polars as pl

try:
    import pandera.polars as pa
except ImportError as error:
    raise ImportError(
        "tickcheck.integrations.pandera needs Pandera: pip install 'tickcheck[pandera]'"
    ) from error

from tickcheck.checks.base import AnyCheck
from tickcheck.config import Config, load_config
from tickcheck.model import ConfigError
from tickcheck.params import CheckParams
from tickcheck.runner import open_data, plan_check


def schema_checks(config: Config | Mapping[str, Any] | str | Path) -> list[pa.Check]:
    """One Pandera check for each check in `config`, for the `checks` of a `DataFrameSchema`.

    The rows with a violation are Pandera's failure cases. A finding about something absent has no
    row, so `missing_bars` fails without one. A check of severity `warn` or `info` only makes
    Pandera warn.

    Raises `ConfigError` right away when the config has a mistake in it.
    """
    config = load_config(config)
    if not config.checks:
        raise ConfigError("the config has no checks")
    return [
        pa.Check(
            _judge(config, *plan_check(name, options.params, config.kind)),
            name=name,
            raise_warning=options.severity != "error",
        )
        for name, options in config.checks.items()
    ]


def _judge(
    config: Config, check: AnyCheck, params: CheckParams
) -> Callable[[pa.PolarsData], pl.LazyFrame | bool]:
    def judge(data: pa.PolarsData) -> pl.LazyFrame | bool:
        """Whether each row is fine, or False when what is wrong has no row."""
        with open_data(data.lazyframe, config, "polars") as opened:
            opened.refuse_problems(check, params)
            bad = opened.find(check, params).violations["row"]
            if bad.has_nulls():
                return False
            return pl.LazyFrame({"row": pl.int_range(opened.info.rows, eager=True)}).select(
                ~pl.col("row").is_in(bad.implode())
            )

    return judge
