# tickcheck

tickcheck finds errors in market data: trades, quotes, order books and bars. Each check has a
precise, written definition and gives the same result on [Polars](https://pola.rs) and on
[DuckDB](https://duckdb.org). It reports the rows that break a check and never changes your data.

**Early development:** tickcheck is not on PyPI yet, and checks are still being added. The
[list of checks](https://broiisapro.github.io/tickcheck/checks/) shows the ones that work today.

## Install

tickcheck needs Python 3.11 or newer. Until the first release, install it from GitHub:

```bash
pip install "git+https://github.com/broiisapro/tickcheck"
```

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

## Documentation

- [Install and quick start](https://broiisapro.github.io/tickcheck/)
- [Checks](https://broiisapro.github.io/tickcheck/checks/), each with its definition and limits
- [Configuration](https://broiisapro.github.io/tickcheck/guide/configuration/)
- [Architecture](https://broiisapro.github.io/tickcheck/architecture/)

## Limits

- A run looks at a whole file or table at once. It doesn't follow a live feed.
- An order book has to be given as full snapshots, not as single updates.
- A check finds what its definition says. Data that passes can still be wrong.

## Development

With [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/broiisapro/tickcheck
cd tickcheck
uv sync --frozen --all-extras
uv run pytest -q
```

[MIT licence](https://github.com/broiisapro/tickcheck/blob/main/LICENSE).
