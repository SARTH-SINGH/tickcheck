"""Run everything that version 1 promises, from a fresh clone, and print PASS or FAIL for each line.

    python scripts/verify_phase1.py
    python scripts/verify_phase1.py --work /tmp/v
    python scripts/verify_phase1.py --work /tmp/v --only "score.py"

It clones the last commit of this repository into a temporary folder, so changes that aren't
committed are not tested, and nothing outside that folder is written. It needs uv and git, and the
network for packages that uv doesn't have yet.

With `--work` it uses that new folder and leaves it there. Then `--only` runs the lines that contain
a text again on what is there, without cloning.

Exits with 1 unless every line passed. The example on live exchange data is not part of it.
"""

import argparse
import shlex
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = "uv run --no-sync"

BUG_TESTS = (
    "test_single_gap_reports_expected_and_received",
    "test_dst_transition_day_session_bounds",
    "test_staleness_measured_in_event_time_not_wall_time",
    "test_ms_stored_as_ns_detected",
    "test_every_check_identical_across_backends",
    "test_json_schema_version_and_stability",
)
"""Tests for the classic mistakes. They must exist, so that nobody can lose one unnoticed."""


@dataclass(frozen=True)
class Line:
    """A command, the exit code it should have, and texts it should print."""

    command: str
    code: int = 0
    prints: tuple[str, ...] = ()

    def problem(self, folder: Path) -> str | None:
        """Run it in `folder`. What went wrong, if anything did."""
        done = subprocess.run(
            shlex.split(self.command),
            cwd=folder,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        missing = [text for text in self.prints if text not in done.stdout]
        if done.returncode == self.code and not missing:
            return None
        why = [f"exit code {done.returncode}, expected {self.code}"]
        why += [f"didn't print {text!r}" for text in missing]
        return "\n".join([*why, *done.stdout.splitlines()[-20:]])


def data_lines(kind: str, rows: int, out: Path, run: str = RUN) -> list[Line]:
    """Make data with errors, find them on both engines, and compare with the truth."""
    data, labels = quoted(out / f"{kind}.parquet"), quoted(out / f"{kind}_labels.json")
    polars, duckdb = quoted(out / f"{kind}.json"), quoted(out / f"{kind}_duck.json")
    page = quoted(out / f"{kind}.html")
    check = f"{run} tickcheck run --config examples/{kind}_checks.yaml {data}"
    return [
        Line(
            f"{run} python -m tickcheck.synth --kind {kind} --rows {rows} --inject all --seed 3 "
            f"--out {data} --labels {labels}"
        ),
        Line(f"{check} --json {polars} --html {page}", code=1, prints=("NOT OK",)),
        Line(f"{run} python scripts/score.py {polars} {labels}", prints=("precision=1.000",)),
        Line(f"{check} --backend duckdb --json {duckdb}", code=1, prints=("NOT OK",)),
        Line(f"{run} python scripts/compare_reports.py {polars} {duckdb}", prints=("identical",)),
    ]


def quoted(path: Path) -> str:
    return shlex.quote(str(path))


def all_lines(rows: int, out: Path) -> list[Line]:
    """Every line after cloning, to run in the clone."""
    dist = quoted(out / "dist")
    twine = shlex.quote(f"uvx twine@7.0.0 check --strict {dist}/*")
    return [
        Line("uv sync --frozen --all-extras"),
        Line("cp .env.example .env"),
        Line(f"{RUN} ruff check ."),
        Line(f"{RUN} mypy tickcheck"),
        Line(f"{RUN} pytest -q -n auto"),
        Line(f'{RUN} pytest --collect-only -q -k "{" or ".join(BUG_TESTS)}"', prints=BUG_TESTS),
        *(line for kind in ("trades", "quotes", "bars") for line in data_lines(kind, rows, out)),
        Line(f"uv build --out-dir {dist}"),
        Line(f"sh -c {twine}"),
        Line(f"{RUN} mkdocs build --strict --site-dir {quoted(out / 'site')}"),
    ]


def report(lines: Sequence[Line], folder: Path) -> bool:
    """Run every line in `folder`, also after one failed. Whether all of them passed."""
    passed = 0
    for line in lines:
        started = time.monotonic()
        problem = line.problem(folder)
        passed += problem is None
        result = "PASS" if problem is None else "FAIL"
        print(f"{result} {time.monotonic() - started:6.1f}s  {line.command}", flush=True)
        if problem is not None:
            print("\n".join(f"      {text}" for text in problem.splitlines()), flush=True)
    print(f"{passed} of {len(lines)} passed", flush=True)
    return passed == len(lines) > 0


def from_a_clone(rows: int, work: Path) -> bool:
    clone = work / "tickcheck"
    subprocess.run(["git", "clone", "--quiet", ROOT, clone], check=True)
    commit = subprocess.run(
        ["git", "log", "-1", "--format=%h %s"],
        cwd=clone,
        capture_output=True,
        text=True,
        check=True,
    )
    print(f"Commit {commit.stdout.strip()}", flush=True)
    return report(all_lines(rows, work), clone)


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--rows", type=int, default=1_000_000, help="rows of each kind of data")
    parser.add_argument("--work", type=Path, help="a new folder to work in, which stays")
    parser.add_argument("--only", help="only lines with this text, on what --work already has")
    options = parser.parse_args(arguments)
    if options.only:
        if options.work is None:
            parser.error("--only needs --work")
        work = options.work.resolve()
        lines = [line for line in all_lines(options.rows, work) if options.only in line.command]
        return 0 if report(lines, work / "tickcheck") else 1
    if options.work is not None:
        options.work.mkdir(parents=True)  # Fails if it is there: it may hold someone's files.
        return 0 if from_a_clone(options.rows, options.work.resolve()) else 1
    with tempfile.TemporaryDirectory() as folder:
        return 0 if from_a_clone(options.rows, Path(folder).resolve()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
