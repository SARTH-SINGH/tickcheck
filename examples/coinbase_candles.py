"""Check a few days of real crypto candles from the public Coinbase Exchange service.

No key is needed. The answers are kept in a cache folder in your home, and none of the data belongs
in this repository. A minute without a trade has no candle.

    uv run python examples/coinbase_candles.py --out report.html
    uv run python examples/coinbase_candles.py --product ETH-USD --granularity 3600 --days 30
"""

import argparse
import json
import sys
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import yaml
from _download import DownloadError, cache_folder, download
from _report import name, write

import tickcheck

BASE = "https://api.exchange.coinbase.com"
HERE = Path(__file__).parent
PAGE = 300  # The most candles the service gives in one answer.
PAUSE = 0.2  # Seconds between requests, to stay well inside the service's limit.
# The order of the numbers in one candle of an answer.
FIELDS = ("ts", "low", "high", "open", "close", "volume")


def to_frame(product: str, candles: Sequence[Sequence[float]]) -> pl.DataFrame:
    """One row for each time, oldest first."""
    by_time = {candle[0]: candle for candle in candles}
    rows = [dict(zip(FIELDS, by_time[ts], strict=True)) for ts in sorted(by_time)]
    schema = {field: pl.Int64 if field == "ts" else pl.Float64 for field in FIELDS}
    frame = pl.DataFrame(rows, schema=schema, strict=False)
    return frame.select(
        "ts", pl.lit(product).alias("symbol"), "open", "high", "low", "close", "volume"
    )


def _read(path: Path) -> list[list[float]]:
    """The candles in a saved answer. An answer that isn't candles is thrown away."""
    try:
        answer = json.loads(path.read_bytes())
    except ValueError:
        answer = None
    if isinstance(answer, list) and all(
        isinstance(candle, list)
        and len(candle) == len(FIELDS)
        and all(isinstance(number, int | float) for number in candle)
        for candle in answer
    ):
        return answer
    path.unlink()
    raise DownloadError(f"{path.name}: the answer is not a list of candles")


def _iso(seconds: int) -> str:
    return f"{datetime.fromtimestamp(seconds, UTC):%Y-%m-%dT%H:%M:%SZ}"


def fetch(product: str, granularity: int, start: int, end: int) -> list[list[float]]:
    """Every candle that starts in [start, end), asked for a page at a time."""
    candles = []
    for first in range(start, end, PAGE * granularity):
        last = min(first + PAGE * granularity, end) - granularity  # The service includes it.
        path = cache_folder() / "coinbase" / f"{product}-{granularity}-{first}-{last}.json"
        if not path.exists():
            query = f"granularity={granularity}&start={_iso(first)}&end={_iso(last)}"
            download(f"{BASE}/products/{product}/candles?{query}", path, max_bytes=1 << 20)
            time.sleep(PAUSE)
        candles += [candle for candle in _read(path) if start <= candle[0] < end]
    return candles


def _at_least_one(value: str) -> int:
    if not value.isdigit() or int(value) < 1:
        raise argparse.ArgumentTypeError("the number of days must be at least 1")
    return int(value)


def _day_that_has_begun(value: str) -> date:
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a date such as 2026-12-01") from None
    # Only whole days are asked for, so that what is saved never changes.
    if day > datetime.now(UTC).date():
        raise argparse.ArgumentTypeError(f"the day before {day} is not over yet")
    return day


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check candles from Coinbase Exchange.")
    parser.add_argument("--product", type=name, default="BTC-USD")
    parser.add_argument(
        "--granularity",
        type=int,
        choices=(60, 300, 900, 3600, 21600, 86400),
        default=60,
        help="seconds in one candle",
    )
    parser.add_argument("--days", type=_at_least_one, default=3)
    parser.add_argument(
        "--end",
        type=_day_that_has_begun,
        default=datetime.now(UTC).date(),
        help="the day after the last one wanted, at 00:00 UTC; by default, today",
    )
    parser.add_argument("--backend", choices=("polars", "duckdb"), default="polars")
    parser.add_argument("--out", type=Path, help="the HTML report; by default, in the cache folder")
    args = parser.parse_args(argv)

    first_day = args.end - timedelta(days=args.days)
    start, end = (
        int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp())
        for day in (first_day, args.end)
    )
    stem = f"coinbase-{args.product}-{args.granularity}-{first_day}-{args.end}"
    out = args.out or cache_folder() / "reports" / f"{stem}.html"
    config: dict[str, Any] = yaml.safe_load((HERE / "bars_checks.yaml").read_text())
    config |= {"ts_unit": "s", "sessions": "24/7"}  # Crypto never closes.
    try:
        candles = fetch(args.product, args.granularity, start, end)
        if not candles:
            raise DownloadError(f"no candles for {args.product} from {first_day} to {args.end}")
        report = tickcheck.run(to_frame(args.product, candles), config, backend=args.backend)
        write(report, out)
    except (DownloadError, tickcheck.TickcheckError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
