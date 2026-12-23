"""Writes `docs/scores.md` and the table of scores in `README.md` from runs on generated data.

    uv run python docs/_scores.py            # write both
    uv run python docs/_scores.py --check    # fail if either is out of date

Each score comes from `scripts/score.py`, which compares a report with the labels of the errors
that `tickcheck.synth` put into clean data.
"""

import argparse
import importlib.util
import math
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tickcheck
from tickcheck.checks import registry
from tickcheck.model import KINDS
from tickcheck.synth import generate

ROOT = Path(__file__).parents[1]
SEEDS = (1, 2, 3, 4, 5)
ROWS = 100_000
START, END = "<!-- scores: start -->", "<!-- scores: end -->"


@dataclass(frozen=True)
class Row:
    """One check on one kind of data, over all the seeds."""

    check: str
    kind: str
    errors: int
    findings: int
    precision: float  # The lowest of any seed, like `recall`.
    recall: float


def number(score: float) -> str:
    """Three decimals, always rounded down, so that nothing imperfect is shown as 1.000."""
    return f"{math.floor(score * 1000 + 1e-9) / 1000:.3f}"


def _scorer() -> Callable[..., Any]:
    spec = importlib.util.spec_from_file_location("tickcheck_score", ROOT / "scripts" / "score.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("scripts/score.py can't be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    scorer: Callable[..., Any] = module.score
    return scorer


def measure() -> list[Row]:
    """Run every check, with its default parameters, on every kind of data it works on."""
    score = _scorer()
    rows = []
    for kind in KINDS:
        names = sorted(
            name
            for name, check in registry().items()
            # Not those of plugins, which someone may have installed.
            if type(check).__module__.startswith("tickcheck.") and kind in check.kinds
        )
        config = {"kind": kind, "sessions": "XNYS", "checks": dict.fromkeys(names)}
        runs: dict[str, list[tuple[Any, int, int]]] = {name: [] for name in names}
        for seed in SEEDS:
            data, labels = generate(kind, ROWS, seed, "all")
            for result in tickcheck.run(data, config).results:
                if result.status == "error":
                    raise RuntimeError(f"{result.check} on {kind}: {result.error}")
                truth = labels.checks.get(result.check, ())
                runs[result.check].append((score(result, truth), len(truth), result.violations))
        for name, seeds in runs.items():
            rows.append(
                Row(
                    name,
                    kind,
                    errors=sum(errors for _, errors, _ in seeds),
                    findings=sum(findings for *_, findings in seeds),
                    precision=float(number(min(one.precision for one, *_ in seeds))),
                    recall=float(number(min(one.recall for one, *_ in seeds))),
                )
            )
    return sorted(rows, key=lambda row: (row.check, row.kind))


def worst(rows: Sequence[Row]) -> dict[str, tuple[float, float]]:
    """Each check's lowest precision and recall on any kind of data."""
    return {
        check: (
            min(row.precision for row in rows if row.check == check),
            min(row.recall for row in rows if row.check == check),
        )
        for check in sorted({row.check for row in rows})
    }


def page(rows: Sequence[Row]) -> str:
    """The whole of `docs/scores.md`."""
    lines = [
        f"| `{r.check}` | {r.kind} | {r.errors} | {r.findings} "
        f"| {number(r.precision)} | {number(r.recall)} |"
        for r in rows
    ]
    return f"""# Precision and recall

<!-- Written by docs/_scores.py. Don't edit it by hand. -->

**These are errors put into generated data on purpose, not errors found in real data.**

For each kind of data, `tickcheck.synth` makes about {ROWS:,} rows of clean data and then damages
them, keeping a list of the rows it damaged. Every check runs with its default parameters and the
opening hours of US stocks (`XNYS`). This is done {len(SEEDS)} times, with a different random seed
each time.

- **Precision** is the share of the rows a check reported that had an error put into them.
- **Recall** is the share of the rows with an error that the check reported.

Each score is the lowest of the {len(SEEDS)} runs. The two counts are totals over all of them.

| Check | Data | Errors put in | Rows reported | Precision | Recall |
|---|---|---|---|---|---|
{chr(10).join(lines)}

## What these numbers don't say

- How often real data is wrong.
- Whether a finding on real data matters. The defaults may be noisy on a market that doesn't look
  like the generated one.
- How a check does on an error of a shape the generator doesn't make. The checks and the errors come
  from the same project, so a score of 1.000 says that a check does what its definition says.

## Measure them again

From a clone of the repository:

```bash
uv run python docs/_scores.py --check
```

It runs everything above and fails if this page or the table in the README no longer matches.
"""


def readme_table(rows: Sequence[Row]) -> str:
    lines = [
        f"| `{check}` | {number(precision)} | {number(recall)} |"
        for check, (precision, recall) in worst(rows).items()
    ]
    return "\n".join(["| Check | Precision | Recall |", "|---|---|---|", *lines])


def _with_table(readme: str, rows: Sequence[Row]) -> str:
    before, start, rest = readme.partition(START)
    _, end, after = rest.partition(END)
    if not start or not end:
        raise RuntimeError(f"README.md needs the lines {START} and {END}")
    return f"{before}{START}\n{readme_table(rows)}\n{END}{after}"


def shown_on_page(text: str) -> dict[tuple[str, str], tuple[float, float]]:
    score = r"([\d.]+)"
    found = re.findall(rf"^\| `(\w+)` \| (\w+) \| \d+ \| \d+ \| {score} \| {score} \|$", text, re.M)
    return {(check, kind): (float(p), float(r)) for check, kind, p, r in found}


def shown_in_readme(text: str) -> dict[str, tuple[float, float]]:
    table = text.partition(START)[2].partition(END)[0]
    found = re.findall(r"^\| `(\w+)` \| ([\d.]+) \| ([\d.]+) \|$", table, re.M)
    return {check: (float(p), float(r)) for check, p, r in found}


def main(argv: Sequence[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description="Write the pages of precision and recall.")
    parser.add_argument("--check", action="store_true", help="change nothing; fail if out of date")
    args = parser.parse_args(argv)

    rows = measure()
    scores, readme = root / "docs" / "scores.md", root / "README.md"
    wanted = {
        scores: page(rows),
        readme: _with_table(readme.read_text(encoding="utf-8"), rows),
    }
    if not args.check:
        for path, text in wanted.items():
            path.write_text(text, encoding="utf-8")
        return 0
    stale = [p for p, text in wanted.items() if p.read_text(encoding="utf-8") != text]
    for path in stale:
        print(f"out of date: {path.relative_to(root)}", file=sys.stderr)
    if stale:
        print("Write them again with: uv run python docs/_scores.py", file=sys.stderr)
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
