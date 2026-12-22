"""Data-quality checks for market data, with the same results on Polars and DuckDB."""

__version__ = "0.1.0"

from tickcheck.config import Config, load_config
from tickcheck.model import CheckResult, ConfigError, DataError, Report, Sample, TickcheckError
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
    "run",
]
