"""Compare a report with the labels of generated data.

    python scripts/score.py report.json labels.json

Prints precision and recall for each check. Precision is the share of reported violations that
are real, recall the share of real ones that were reported. Exits with 1 unless both are 1.000
for every check in the report.

A report shows at most 20 violations of a check. When there are more, the ones it doesn't show
count as wrong, so the numbers can only be too low, never too high.
"""

import sys
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from tickcheck.report import CheckResult, Report
from tickcheck.synth import Label, Labels


@dataclass(frozen=True)
class Score:
    check: str
    precision: float
    recall: float
    note: str

    @property
    def perfect(self) -> bool:
        return self.precision == self.recall == 1 and not self.note.startswith("error")

    def __str__(self) -> str:
        numbers = f"precision={self.precision:.3f} recall={self.recall:.3f}"
        return f"{self.check:<24}{numbers}  {self.note}"


def score(result: CheckResult, labels: tuple[Label, ...]) -> Score:
    truth = {(label.row, label.symbol, label.ts_ns) for label in labels}
    shown = {(sample.row, sample.symbol, sample.ts_ns) for sample in result.samples}
    right = len(truth & shown)
    # Nothing reported means nothing wrong, and nothing to find means nothing missed.
    precision = right / result.violations if result.violations else 1.0
    recall = right / len(truth) if truth else 1.0
    note = f"{result.violations} reported, {len(truth)} real"
    if result.status == "error":
        note = f"error: {result.error}"
    elif result.violations > len(result.samples):
        note += f", only {len(result.samples)} shown"
    return Score(result.check, precision, recall, note)


def main(arguments: list[str]) -> int:
    if len(arguments) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        report = Report.model_validate_json(Path(arguments[0]).read_text(encoding="utf-8"))
        labels = Labels.model_validate_json(Path(arguments[1]).read_text(encoding="utf-8"))
    except (OSError, ValidationError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if (report.kind, report.rows) != (labels.kind, labels.rows):
        print("error: the report and the labels are about different data", file=sys.stderr)
        return 2
    scores = [score(result, labels.checks.get(result.check, ())) for result in report.results]
    for item in scores:
        print(item)
    for name in sorted(set(labels.checks) - {item.check for item in scores}):
        print(f"{name:<24}not in the report")
    return 0 if all(item.perfect for item in scores) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
