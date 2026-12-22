"""Say whether two JSON reports are the same, apart from the engine and the version.

    python scripts/compare_reports.py polars.json duckdb.json

Prints "identical" and exits with 0, or prints "different" with every difference and exits with 1.
"""

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

IGNORED = ("backend", "tickcheck_version")
_NOTHING = object()


def differences(left: Any, right: Any, where: str = "") -> Iterator[str]:
    """One line for each place where the two differ. 1 and 1.0 are different here."""
    if isinstance(left, dict) and isinstance(right, dict):
        for key in [*left, *(key for key in right if key not in left)]:
            place = f"{where}.{key}" if where else key
            yield from differences(left.get(key, _NOTHING), right.get(key, _NOTHING), place)
    elif isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        for at, (one, other) in enumerate(zip(left, right, strict=True)):
            yield from differences(one, other, f"{where}[{at}]")
    elif type(left) is not type(right) or left != right:
        yield f"{where}: {_show(left)} and {_show(right)}"


def _show(value: Any) -> str:
    if value is _NOTHING:
        return "nothing"
    text = json.dumps(value)
    return text if len(text) <= 80 else f"{text[:77]}..."


def main(arguments: list[str]) -> int:
    if len(arguments) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        left, right = (json.loads(Path(name).read_text(encoding="utf-8")) for name in arguments)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if not (isinstance(left, dict) and isinstance(right, dict)):
        print("error: a report is a JSON object", file=sys.stderr)
        return 2
    for report in (left, right):
        for key in IGNORED:
            report.pop(key, None)
    found = list(differences(left, right))
    print("different" if found else "identical")
    for line in found:
        print(f"  {line}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
