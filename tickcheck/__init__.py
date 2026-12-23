"""Data-quality checks for market data, with the same results on Polars and DuckDB."""

__version__ = "1.0.0"

from tickcheck.config import Config, load_config
from tickcheck.model import ConfigError, DataError, TickcheckError
from tickcheck.report import CheckResult, Report, Sample, read_report
from tickcheck.runner import run

__all__ = [
    "CheckResult",
    "Config",
    "ConfigError",
    "DataError",
    "Report",
    "Sample",
    "TickcheckError",
    "__version__",
    "load_config",
    "read_report",
    "run",
]
