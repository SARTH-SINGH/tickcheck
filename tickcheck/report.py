"""The outcome of a run, and its JSON form.

The JSON is schema version 1. New optional fields may appear in it. Removing a field, renaming
one or changing what it means needs a new version.
"""

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Final, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from tickcheck.model import Backend, DataError, Kind, Scalar, Severity, Status, format_ts

MAX_SAMPLES: Final = 20
SCHEMA_VERSION: Final = 1


def visible(text: object) -> str:
    """Text from the data with control characters written out, such as `\\x1b`.

    A symbol could otherwise clear a terminal or turn the text around it backwards.
    """
    return "".join(
        c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in str(text)
    )


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Sample(_Model):
    """One violation. `row` is null when the finding is about something absent."""

    row: int | None
    symbol: str | None
    ts_ns: int | None
    fields: dict[str, Scalar]
    message: str

    @property
    def place(self) -> tuple[str, str, str]:
        """Row, symbol and time as text."""
        return (
            "no row" if self.row is None else f"row {self.row}",
            "no symbol" if self.symbol is None else self.symbol,
            "no time" if self.ts_ns is None else format_ts(self.ts_ns),
        )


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

    @property
    def is_warning(self) -> bool:
        """It failed, but its severity lets the report stay ok."""
        return self.status == "fail" and self.severity != "error"

    @property
    def outcome(self) -> str:
        """The result in one line, without its status."""
        if self.status == "error":
            return f"could not finish: {self.error}"
        if self.status == "skipped":
            return f"none of {_count(self.rows_skipped, 'row')} could be judged"
        checked = _count(self.rows_checked, "row")
        if self.rows_skipped:
            checked += f" ({self.rows_skipped:,} skipped)"
        if self.status == "pass":
            return checked
        return f"{_count(self.violations, 'violation')} in {checked}"


def _count(number: int, thing: str) -> str:
    return f"{number:,} {thing}{'' if number == 1 else 's'}"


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

    @property
    def outcome(self) -> str:
        """How many checks ended in which way, in one line."""
        counts = {
            "failed": self.failed,
            "could not finish": self.errors,
            "passed": self.passed,
            "skipped": self.skipped,
        }
        return ", ".join(f"{count} {name}" for name, count in counts.items() if count)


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

    def to_html(self) -> str:
        """The report as one HTML page that needs no other file and no network."""
        from tickcheck.html import render  # Jinja is only needed here.

        return render(self)

    def to_text(self, samples: int = 5) -> str:
        """The report for a terminal, with the first `samples` violations of each check."""
        width = max((len(result.check) for result in self.results), default=0)
        lines = [self.about]
        for result in self.results:
            status = (
                result.status if result.status in ("pass", "skipped") else result.status.upper()
            )
            level = f", severity {result.severity}" if result.is_warning else ""
            lines.append(f"{status:<8} {result.check:<{width}}  {result.outcome}{level}")
            shown = result.samples[:samples]
            lines += [f"    {', '.join(s.place)}: {s.message}" for s in shown]
            if shown and result.violations > len(shown):
                lines.append(f"    and {result.violations - len(shown):,} more")
        lines.append(f"{'OK' if self.summary.ok else 'NOT OK'}: {self.summary.outcome}")
        return "".join(f"{visible(line)}\n" for line in lines)

    @property
    def about(self) -> str:
        """What was checked, in one line."""
        parts = [self.kind, _count(self.rows, "row"), _count(self.symbols, "symbol")]
        if self.first_ts is not None:
            parts.append(f"{self.first_ts} to {self.last_ts}")
        return ", ".join(parts)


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
