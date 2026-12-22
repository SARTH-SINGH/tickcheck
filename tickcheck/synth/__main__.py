"""Write generated data and its labels to files. See `python -m tickcheck.synth --help`."""

import argparse
import sys
from pathlib import Path

from tickcheck.model import KINDS
from tickcheck.synth.base import PLACES, generate, write


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tickcheck.synth", description=__doc__)
    parser.add_argument("--kind", choices=KINDS, required=True)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--inject", default="none", help="all, none, or names of checks: a,b")
    parser.add_argument("--places", type=int, default=PLACES, help="errors of each type")
    parser.add_argument("--out", type=Path, required=True, help=".parquet or .csv")
    parser.add_argument("--labels", type=Path, help="where to write the labels, as JSON")
    options = parser.parse_args(arguments)
    names = {"all": "all", "none": ()}.get(options.inject, options.inject.split(","))
    try:
        data, labels = generate(options.kind, options.rows, options.seed, names, options.places)
        write(data, labels, options.out, options.labels)
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    found = ", ".join(f"{name} {len(items)}" for name, items in labels.checks.items())
    print(f"{options.out}: {data.height} rows of {options.kind}. Errors: {found or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
