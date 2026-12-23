# tickcheck

tickcheck catches the ways market data goes wrong: sequence gaps, crossed books, stale quotes,
outlier prints, trades outside the session and broken OHLC bars, each with a precise, documented
definition. Every check runs identically on [Polars](https://pola.rs) and
[DuckDB](https://duckdb.org), is tested against injected errors with known ground truth, and reports
results as text, JSON, HTML or a failing pytest assertion. It never changes your data.

**Early development:** tickcheck is not on PyPI yet, and its interface can still change.

## Install

tickcheck needs Python 3.11 or newer. Until the first release, install it from GitHub:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install "git+https://github.com/broiisapro/tickcheck"
```

On Windows, the second line is `.venv\Scripts\activate`.

To run checks on DuckDB as well, install the extra:

```bash
pip install "tickcheck[duckdb] @ git+https://github.com/broiisapro/tickcheck"
```

## Example

```python
import polars as pl
import tickcheck

columns = ["ts", "symbol", "price", "size"]
rows = [("2026-03-09T13:30:00Z", "ACME", 101.5, 200), ("2026-03-09T13:30:01Z", "ACME", 0.0, 100)]
trades = pl.DataFrame(rows, schema=columns, orient="row")
report = tickcheck.run(trades, {"kind": "trades", "checks": {"nonpositive_values": None}})
for sample in report.results[0].samples:
    print(sample.row, sample.symbol, sample.message)
```

It prints the row that is wrong, counting from 0:

```text
1 ACME price is 0.0
```

`tickcheck.run` also takes the path of a Parquet or CSV file, and a config written in YAML or TOML.

The same from the command line, with the config in a file:

```bash
tickcheck run --config checks.yaml trades.parquet --html report.html
```

It exits with 0 when the data is fine, 1 when it isn't, and 2 when the config or the data can't be used.

## See a report

tickcheck can make data with errors in it, so you can see a report before you use your own. Save
this as `checks.yaml`, in the folder you are in:

```yaml
kind: trades
sessions: XNYS
checks:
  nonpositive_values:
  timestamp_resolution:
  monotonic_timestamps:
  duplicate_rows:
  sequence_gaps:
  out_of_session:
  outlier_prints:
```

Then make a file of trades with errors in it, and check it:

```bash
python -m tickcheck.synth --kind trades --rows 100000 --inject all --seed 3 --out trades.parquet
tickcheck run --config checks.yaml trades.parquet --html report.html
```

The second command lists what it found, exits with 1 and ends with:

```text
NOT OK: 7 failed
```

Open `report.html` in a browser. This is the top of it:

![The report: seven checks failed, with the number of violations of each and the first rows found](https://raw.githubusercontent.com/broiisapro/tickcheck/main/docs/img/report.png)

The data starts in 1970 because some of the injected errors are times in the wrong unit.

## Checks

| Check | A violation is | Data |
|---|---|---|
| `nonpositive_values` | a price or size of zero or less | all |
| `timestamp_resolution` | a time that can't be right, such as one in the wrong unit | all |
| `monotonic_timestamps` | a time before the previous one of its symbol | all |
| `duplicate_rows` | a row that repeats an earlier one | all |
| `sequence_gaps` | a jump in the sequence numbers | book_l2, quotes, trades |
| `crossed_book` | a best bid above the best ask | book_l2, quotes |
| `locked_book` | a best bid equal to the best ask | book_l2, quotes |
| `stale_quotes` | too long without a quote while the market is open | quotes |
| `outlier_prints` | a price far from those just before it | trades |
| `out_of_session` | a trade while the market is closed | trades |
| `ohlc_consistency` | a bar whose own numbers contradict each other | bars |
| `missing_bars` | a bar that should be there and isn't | bars |
| `price_jump` | a large move from one close to the next, such as an unadjusted split | bars |

The exact definitions, with every parameter and default, are in the
[documentation](https://broiisapro.github.io/tickcheck/checks/).

## Precision and recall

Measured on generated data with errors put in on purpose, not on real data. Each number is the
lowest over five random seeds and every kind of data the check works on.
[How it is measured](https://broiisapro.github.io/tickcheck/scores/).

<!-- scores: start -->
| Check | Precision | Recall |
|---|---|---|
| `crossed_book` | 1.000 | 1.000 |
| `duplicate_rows` | 1.000 | 1.000 |
| `locked_book` | 1.000 | 1.000 |
| `missing_bars` | 1.000 | 1.000 |
| `monotonic_timestamps` | 1.000 | 1.000 |
| `nonpositive_values` | 1.000 | 1.000 |
| `ohlc_consistency` | 1.000 | 1.000 |
| `out_of_session` | 1.000 | 1.000 |
| `outlier_prints` | 1.000 | 1.000 |
| `price_jump` | 1.000 | 1.000 |
| `sequence_gaps` | 1.000 | 1.000 |
| `stale_quotes` | 1.000 | 1.000 |
| `timestamp_resolution` | 1.000 | 1.000 |
<!-- scores: end -->

## Try it on real data

From a clone, these download public data without a key, check it and write an HTML report:

```bash
uv run python examples/tardis_sample.py       # a free day of trades from tardis.dev
uv run python examples/coinbase_candles.py    # three days of candles from Coinbase
```

## Documentation

- [Install and quick start](https://broiisapro.github.io/tickcheck/)
- [Checks](https://broiisapro.github.io/tickcheck/checks/), each with its definition and limits
- [Configuration](https://broiisapro.github.io/tickcheck/guide/configuration/)
- [Command line, reports and tests](https://broiisapro.github.io/tickcheck/guide/reports/)
- [In Dagster](https://broiisapro.github.io/tickcheck/integrations/dagster/) and
  [in Pandera](https://broiisapro.github.io/tickcheck/integrations/pandera/)
- [In a pipeline](https://broiisapro.github.io/tickcheck/guide/pipelines/),
  [data in chunks](https://broiisapro.github.io/tickcheck/guide/streaming/) and
  [your own checks](https://broiisapro.github.io/tickcheck/guide/plugins/)
- [Architecture](https://broiisapro.github.io/tickcheck/architecture/)
- [Public API and versions](https://broiisapro.github.io/tickcheck/api/)

## Limits

- `tickcheck.run` and the command line look at a whole file or table at once. For data that arrives
  in chunks, use [`Stream`](https://broiisapro.github.io/tickcheck/guide/streaming/). tickcheck
  doesn't connect to a live feed itself.
- An order book has to be given as full snapshots, not as single updates.
- A check finds what its definition says. Data that passes can still be wrong.
- The defaults are a starting point. Try them on your own data before you act on what they find.

## Development

With [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/broiisapro/tickcheck
cd tickcheck
uv sync --frozen --all-extras
uv run pytest -q -n auto
```

[MIT licence](https://github.com/broiisapro/tickcheck/blob/main/LICENSE).
