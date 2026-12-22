"""The words the whole library shares: kinds, columns, results and errors."""

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Final, Literal, get_args

import polars as pl
from pydantic import BaseModel, ConfigDict, Field

Kind = Literal["trades", "quotes", "book_l2", "bars"]
Backend = Literal["polars", "duckdb"]
Severity = Literal["error", "warn", "info"]
Status = Literal["pass", "fail", "skipped", "error"]
TimeUnit = Literal["d", "s", "ms", "us", "ns"]
Scalar = bool | int | float | str | None

KINDS: Final[tuple[Kind, ...]] = get_args(Kind)
NS_PER_UNIT: Final[Mapping[TimeUnit, int]] = MappingProxyType(
    {"d": 86_400 * 10**9, "s": 10**9, "ms": 10**6, "us": 10**3, "ns": 1}
)
MAX_SAMPLES: Final = 20
SCHEMA_VERSION: Final = 1

_FLOAT, _INT, _TEXT = pl.Float64(), pl.Int64(), pl.String()

COLUMNS: Final[Mapping[Kind, Mapping[str, pl.DataType]]] = MappingProxyType(
    {
        "trades": MappingProxyType(
            {
                "price": _FLOAT,
                "size": _FLOAT,
                "side": _TEXT,
                "trade_id": _TEXT,
                "seq": _INT,
                "channel": _TEXT,
            }
        ),
        "quotes": MappingProxyType(
            {
                "bid": _FLOAT,
                "bid_size": _FLOAT,
                "ask": _FLOAT,
                "ask_size": _FLOAT,
                "seq": _INT,
                "channel": _TEXT,
            }
        ),
        "book_l2": MappingProxyType(
            {"side": _TEXT, "price": _FLOAT, "size": _FLOAT, "seq": _INT, "channel": _TEXT}
        ),
        "bars": MappingProxyType(
            {"open": _FLOAT, "high": _FLOAT, "low": _FLOAT, "close": _FLOAT, "volume": _FLOAT}
        ),
    }
)
"""The columns each kind has after `row`, `ts_ns` and `symbol`, in order."""

OPTIONAL: Final[Mapping[Kind, frozenset[str]]] = MappingProxyType(
    {
        "trades": frozenset({"side", "trade_id", "seq", "channel"}),
        "quotes": frozenset({"seq", "channel"}),
        "book_l2": frozenset({"seq", "channel"}),
        "bars": frozenset(),
    }
)
"""Columns the input may leave out. They are then all null."""


class TickcheckError(Exception):
    """Something the user can fix. The message says what and where."""


class ConfigError(TickcheckError):
    """The config can't be read or has a mistake in it."""


class DataError(TickcheckError):
    """The data can't be read, or isn't what the config says it is."""


def format_ts(ts_ns: int) -> str:
    """Nanoseconds since 1970 UTC as ISO 8601 text, with all nine decimals."""
    seconds, nanos = divmod(ts_ns, 10**9)
    return f"{datetime.fromtimestamp(seconds, UTC):%Y-%m-%dT%H:%M:%S}.{nanos:09d}Z"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Sample(_Model):
    """One violation. `row` is null when the finding is about something absent."""

    row: int | None
    symbol: str | None
    ts_ns: int | None
    fields: dict[str, Scalar]
    message: str


class CheckResult(_Model):
    """What one check found."""

    check: str
    status: Status
    severity: Severity
    params: dict[str, object]
    rows_checked: int
    rows_skipped: int
    violations: int
    samples: tuple[Sample, ...] = Field(max_length=MAX_SAMPLES)
    error: str | None = None
    """Why the check could not finish. Only set when `status` is `error`."""


class Summary(_Model):
    """How many checks ended in each status."""

    ok: bool
    """False when a check of severity `error` failed, or any check could not finish."""
    passed: int
    failed: int
    skipped: int
    errors: int
    violations: int

    @classmethod
    def of(cls, results: Iterable[CheckResult]) -> "Summary":
        results = tuple(results)
        count = dict.fromkeys(get_args(Status), 0)
        for result in results:
            count[result.status] += 1
        failed = any(r.status == "fail" and r.severity == "error" for r in results)
        return cls(
            ok=not failed and count["error"] == 0,
            passed=count["pass"],
            failed=count["fail"],
            skipped=count["skipped"],
            errors=count["error"],
            violations=sum(r.violations for r in results),
        )


class Report(_Model):
    """The outcome of one run. Its JSON form is schema version 1."""

    schema_version: Literal[1] = SCHEMA_VERSION
    tickcheck_version: str
    kind: Kind
    backend: Backend
    rows: int
    symbols: int
    first_ts: str | None
    last_ts: str | None
    results: tuple[CheckResult, ...]
    summary: Summary
