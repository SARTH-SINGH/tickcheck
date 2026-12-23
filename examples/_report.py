"""What both examples do with their arguments and their report."""

import argparse
import re
from pathlib import Path

import tickcheck


def name(value: str) -> str:
    """An exchange or a symbol. It goes into an address and a file name, so no slashes or dots up
    front."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value):
        raise argparse.ArgumentTypeError(f"{value!r} is not a name such as BTC-USD")
    return value


def write(report: tickcheck.Report, out: Path) -> None:
    """Print the report and save it as a page."""
    print(report.to_text(), end="")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report.to_html(), encoding="utf-8")
    print(f"Report written to {out}")
