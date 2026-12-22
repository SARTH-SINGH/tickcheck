"""The outcome of a run, and its JSON form.

The JSON is schema version 1. New optional fields may appear in it. Removing a field, renaming
one or changing what it means needs a new version.
"""

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Final, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from tickcheck.model import Backend, DataError, Kind, Scalar, Severity, Status

MAX_SAMPLES: Final = 20
SCHEMA_VERSION: Final = 1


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

    schema_version: Literal[1] = 1
    tickcheck_version: str
    kind: Kind
    backend: Backend
    rows: int
    symbols: int
    first_ts: str | None
    last_ts: str | None
    results: tuple[CheckResult, ...]
    summary: Summary

    @property
    def exit_code(self) -> int:
        """0 when the data is fine, 1 when it isn't or a check could not finish."""
        return 0 if self.summary.ok else 1

    def to_json(self) -> str:
        """The report as JSON text, which `read_report` turns back into an equal report."""
        return self.model_dump_json(indent=2) + "\n"


def read_report(source: str | Path) -> Report:
    """A report from a JSON file."""
    path = Path(source)
    try:
        values: Any = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(values, dict) and values.get("schema_version") not in (None, SCHEMA_VERSION):
            raise DataError(
                f"{path}: a report of schema version {values['schema_version']}, "
                f"but this version of tickcheck reads {SCHEMA_VERSION}"
            )
        return Report.model_validate(values)
    except OSError as error:
        raise DataError(f"{path}: {error.strerror or error}") from error
    except (ValidationError, ValueError) as error:
        raise DataError(f"{path}: not a tickcheck report: {error}") from error
