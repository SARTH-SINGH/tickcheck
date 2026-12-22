"""The result models keep their promises about time text, counts and strictness."""

import pytest
from pydantic import ValidationError

from tickcheck.model import (
    COLUMNS,
    KINDS,
    MAX_SAMPLES,
    CheckResult,
    Report,
    Sample,
    Summary,
    format_ts,
)


def result(status: str, severity: str = "error", violations: int = 0) -> CheckResult:
    return CheckResult.model_validate(
        {
            "check": "c",
            "status": status,
            "severity": severity,
            "params": {},
            "rows_checked": 1,
            "rows_skipped": 0,
            "violations": violations,
            "samples": [],
        }
    )


@pytest.mark.parametrize(
    ("ns", "text"),
    [
        (0, "1970-01-01T00:00:00.000000000Z"),
        (-1, "1969-12-31T23:59:59.999999999Z"),
        (1_772_980_200_123_456_789, "2026-03-08T14:30:00.123456789Z"),
        (2**63 - 1, "2262-04-11T23:47:16.854775807Z"),
        (-(2**63), "1677-09-21T00:12:43.145224192Z"),
    ],
)
def test_time_text_keeps_every_nanosecond(ns: int, text: str) -> None:
    assert format_ts(ns) == text


def test_summary_counts_and_ok() -> None:
    summary = Summary.of([result("pass"), result("fail", "warn", 3), result("skipped")])
    assert (summary.passed, summary.failed, summary.skipped, summary.errors) == (1, 1, 1, 0)
    assert summary.violations == 3
    assert summary.ok  # Only a warning failed.


@pytest.mark.parametrize("bad", [result("fail", "error", 1), result("error", "info")])
def test_not_ok_when_an_error_check_fails_or_any_check_breaks(bad: CheckResult) -> None:
    assert not Summary.of([result("pass"), bad]).ok


def test_results_survive_json_and_refuse_unknown_fields() -> None:
    sample = Sample(row=2**60, symbol="A", ts_ns=2**62 + 1, fields={"x": 0.1}, message="m")
    report = Report(
        tickcheck_version="0",
        kind="trades",
        backend="polars",
        rows=1,
        symbols=1,
        first_ts=format_ts(0),
        last_ts=None,
        results=(result("fail", violations=1).model_copy(update={"samples": (sample,)}),),
        summary=Summary.of([]),
    )
    assert report.schema_version == 1
    assert Report.model_validate_json(report.model_dump_json()) == report
    with pytest.raises(ValidationError):
        Report.model_validate({**report.model_dump(), "extra": 1})


def test_no_more_samples_than_the_cap() -> None:
    sample = {"row": 0, "symbol": "A", "ts_ns": 0, "fields": {}, "message": ""}
    data = result("fail").model_dump()
    CheckResult.model_validate({**data, "samples": [sample] * MAX_SAMPLES})
    with pytest.raises(ValidationError):
        CheckResult.model_validate({**data, "samples": [sample] * (MAX_SAMPLES + 1)})


def test_every_kind_has_columns() -> None:
    assert set(COLUMNS) == set(KINDS) == {"trades", "quotes", "book_l2", "bars"}
