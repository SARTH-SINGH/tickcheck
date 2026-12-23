"""Check a free day of real trades or quotes from tardis.dev.

tardis.dev gives away the first day of every month, without a key. The data is theirs: this script
keeps its download in a cache folder in your home, and none of it belongs in this repository.

    uv run python examples/tardis_sample.py --out report.html
    uv run python examples/tardis_sample.py --kind quotes --symbol ETH-USD --date 2026-11-01
"""

import argparse
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from _download import DownloadError, cache_folder, download
from _report import name, write

import tickcheck

BASE = "https://datasets.tardis.dev/v1"
HERE = Path(__file__).parent
# Their names for tickcheck's columns. Times are in microseconds.
COLUMNS = {
    "trades": {"ts": "timestamp", "size": "amount", "trade_id": "id"},
    "quotes": {
        "ts": "timestamp",
        "bid": "bid_price",
        "bid_size": "bid_amount",
        "ask": "ask_price",
        "ask_size": "ask_amount",
    },
}


def first_of_month(value: str) -> date:
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a date such as 2026-11-01") from None
    if day.day != 1:
        raise argparse.ArgumentTypeError("only the first day of a month is free: use YYYY-MM-01")
    return day


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a free day of data from tardis.dev.")
    parser.add_argument("--kind", choices=sorted(COLUMNS), default="trades")
    parser.add_argument("--exchange", type=name, default="coinbase")
    parser.add_argument("--symbol", type=name, default="BTC-USD")
    parser.add_argument(
        "--date",
        type=first_of_month,
        default=date.today().replace(day=1),
        help="the first day of a month; by default, of this one",
    )
    parser.add_argument("--backend", choices=("polars", "duckdb"), default="polars")
    parser.add_argument("--out", type=Path, help="the HTML report; by default, in the cache folder")
    args = parser.parse_args(argv)

    what = f"{args.exchange}/{args.kind}/{args.date:%Y/%m/%d}/{args.symbol}.csv.gz"
    stem = f"{args.exchange}-{args.kind}-{args.date}-{args.symbol}"
    out = args.out or cache_folder() / "reports" / f"{stem}.html"
    config: dict[str, Any] = yaml.safe_load((HERE / f"{args.kind}_checks.yaml").read_text())
    config |= {"columns": COLUMNS[args.kind], "ts_unit": "us", "sessions": "24/7"}
    # Crypto never closes, so no trade can be outside a session.
    config["checks"].pop("out_of_session", None)
    try:
        data = download(f"{BASE}/{what}", cache_folder() / "tardis" / what)
        write(tickcheck.run(data, config, backend=args.backend), out)
    except (DownloadError, tickcheck.TickcheckError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
