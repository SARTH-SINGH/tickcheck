"""The JSON report is a promise to other programs, so it can't change by accident."""

import json
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from pydantic import ValidationError

import tickcheck
from tickcheck.model import DataError, format_ts
from tickcheck.report import MAX_SAMPLES, CheckResult, Report, Sample, Summary, read_report

SAVED = Path(__file__).parent / "core" / "report_v1.json"
"""A report as version 1 of the schema had it first. Never edit it. A change that this file
doesn't allow needs schema version 2, and a file of its own."""


def result(status: str, severity: str = "error", violations: int = 0, **more: Any) -> CheckResult:
    values = {
        "check": f"{status}_{severity}",
        "status": status,
        "severity": severity,
        "params": {},
        "rows_checked": 1,
        "rows_skipped": 0,
        "violations": violations,
        "samples": (),
    }
    return CheckResult.model_validate(values | more)


def example() -> Report:
    """Every status, every kind of field, and something absent."""
    at = 1_772_980_200_123_456_789
    present = Sample(
        row=2**53 + 1,
        symbol="A",
        ts_ns=at,
        fields={
            "whole": 2**62 + 1,
            "part": 0.1 + 0.2,
            "text": 'x"<é',
            "switch": True,
            "none": None,
        },
        message="expected 101, received 103",
    )
    absent = Sample(row=None, symbol="B", ts_ns=at, fields={}, message="no bar")
    nothing = Sample(row=0, symbol=None, ts_ns=None, fields={}, message="")
    params = {"gap": "5s", "limit": 1.5, "columns": ["a", "b"], "until": None}
    results = (
        result("pass", params=params),
        result("fail", "warn", 3, samples=(present, nothing, absent)),
        result("skipped", "info", rows_checked=0, rows_skipped=1),
        result("error", error="ValueError: broken", rows_checked=0),
    )
    return Report(
        tickcheck_version="0.1.0",
        kind="trades",
        backend="polars",
        rows=2**53 + 2,
        symbols=2,
        first_ts=format_ts(0),
        last_ts=None,
        results=results,
        summary=Summary.of(results),
    )


def broken_promises(saved: Any, now: Any, where: str = "report") -> list[str]:
    """What a program that reads `saved` would miss in `now`. New fields are fine."""
    if isinstance(saved, dict) and isinstance(now, dict):
        missing = [f"{where}.{key} is gone" for key in saved if key not in now]
        shared = [key for key in saved if key in now]
        return missing + [
            line
            for key in shared
            for line in broken_promises(saved[key], now[key], f"{where}.{key}")
        ]
    if isinstance(saved, list) and isinstance(now, list) and len(saved) == len(now):
        pairs = enumerate(zip(saved, now, strict=True))
        return [line for at, (a, b) in pairs for line in broken_promises(a, b, f"{where}[{at}]")]
    same = type(saved) is type(now) and saved == now
    return [] if same else [f"{where} was {saved!r} and is {now!r}"]


def test_json_schema_version_and_stability() -> None:
    saved = json.loads(SAVED.read_text(encoding="utf-8"))
    now = json.loads(example().to_json())
    assert now["schema_version"] == 1
    assert broken_promises(saved, now) == []
    assert read_report(SAVED) == example()


@pytest.mark.parametrize("path", [[], ["summary"], ["results", 1], ["results", 1, "samples", 0]])
def test_the_comparison_notices_every_renamed_field(path: list[str | int]) -> None:
    saved = json.loads(SAVED.read_text(encoding="utf-8"))
    names = saved
    for step in path:
        names = names[step]
    for name in list(names):
        now = json.loads(SAVED.read_text(encoding="utf-8"))
        place = now
        for step in path:
            place = place[step]
        place[f"new_{name}"] = place.pop(name)
        assert broken_promises(saved, now), name
        place[name] = ["another type"]
        assert broken_promises(saved, now), name


def test_a_new_optional_field_keeps_the_promise() -> None:
    saved = json.loads(SAVED.read_text(encoding="utf-8"))
    assert broken_promises(saved, {**saved, "new": 1}) == []


@pytest.mark.parametrize("backend", ["polars", "duckdb"])
def test_a_check_whose_rows_were_all_skipped_shows_skipped(backend: Any) -> None:
    schema = {"ts": pl.Int64, "symbol": pl.String, "price": pl.Float64, "size": pl.Float64}
    data = pl.DataFrame(
        {"ts": [1, 2], "symbol": ["A", "A"], "price": [None, float("nan")], "size": [None, None]},
        schema=schema,
    )
    config = {"kind": "trades", "ts_unit": "ns", "checks": {"nonpositive_values": None}}
    report = tickcheck.run(data, config, backend=backend)
    got = json.loads(report.to_json())
    assert got["results"][0]["status"] == "skipped"
    assert got["results"][0]["rows_checked"] == 0
    assert got["results"][0]["rows_skipped"] == 2
    assert (got["summary"]["passed"], got["summary"]["skipped"]) == (0, 1)


def test_summary_and_exit_code() -> None:
    fine = Summary.of([result("pass"), result("fail", "warn", 3), result("skipped")])
    assert (fine.passed, fine.failed, fine.skipped, fine.errors) == (1, 1, 1, 0)
    assert fine.violations == 3
    assert fine.ok  # Only a warning failed.
    report = example().model_copy(update={"summary": fine})
    assert report.exit_code == 0
    for bad in (result("fail", "error", 1), result("error", "info")):
        summary = Summary.of([result("pass"), bad])
        assert not summary.ok
        assert report.model_copy(update={"summary": summary}).exit_code == 1


def test_only_known_fields_and_no_more_samples_than_the_cap() -> None:
    with pytest.raises(ValidationError):
        Report.model_validate({**example().model_dump(), "extra": 1})
    sample = {"row": 0, "symbol": "A", "ts_ns": 0, "fields": {}, "message": ""}
    assert len(result("fail", samples=[sample] * MAX_SAMPLES).samples) == MAX_SAMPLES
    with pytest.raises(ValidationError):
        result("fail", samples=[sample] * (MAX_SAMPLES + 1))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"schema_version": 2}', "schema version 2"),
        ("{", "not a tickcheck report"),
        ("[]", "not a tickcheck report"),
        ('{"schema_version": 1}', "not a tickcheck report"),
    ],
)
def test_files_that_are_not_reports(tmp_path: Path, text: str, expected: str) -> None:
    path = tmp_path / "r.json"
    path.write_text(text)
    with pytest.raises(DataError, match=expected):
        read_report(path)
    with pytest.raises(DataError, match="nope"):
        read_report(tmp_path / "nope.json")
