# Configuration

A config says what your data is and which checks to run on it. Write it as a `.yaml`, `.yml` or
`.toml` file, or pass the same keys as a Python dictionary.

| Key | Needed | Meaning |
|---|---|---|
| `kind` | yes | `trades`, `quotes`, `book_l2` or `bars` |
| `columns` | no | Your column names, where they differ from tickcheck's |
| `ts_unit` | for whole-number times | `d`, `s`, `ms`, `us` or `ns` |
| `sessions` | no | When the market is open |
| `checks` | yes, to run anything | The checks to run, each with its settings |

A key that tickcheck doesn't know is an error, so a typing mistake can't silently turn a check off.

## The data

`tickcheck.run` takes a Polars DataFrame or LazyFrame, a DuckDB relation, or the path of a Parquet
or CSV file. A path may be a pattern such as `trades/*.parquet`, and you can pass a list of paths.

Every kind has `ts` (the time) and `symbol`. The other columns are:

| Kind | Needed | Optional |
|---|---|---|
| `trades` | `price`, `size` | `side`, `trade_id`, `seq`, `channel` |
| `quotes` | `bid`, `bid_size`, `ask`, `ask_size` | `seq`, `channel` |
| `book_l2` | `side`, `price`, `size` | `seq`, `channel` |
| `bars` | `open`, `high`, `low`, `close`, `volume` | |

A `book_l2` input holds full snapshots: the rows with the same symbol and time are one book.

The order of the rows is taken as the order in which the data arrived. A missing value, NaN or
infinity is never counted as an error. A row that a check can't judge is counted as skipped.

Lines without any value at the end of a CSV file are ignored, also those of only commas. Anywhere
else, such a line is a row without values, so that row numbers match the file.

### Column names

`columns` maps tickcheck's name, on the left, to the name in your data:

```yaml
kind: trades
columns:
  ts: exchange_time
  symbol: ticker
  price: px
  size: qty
checks:
  nonpositive_values:
```

### Times

`ts` can be a timestamp column, a date column, ISO 8601 text, or a whole number counted from 1970.
A time without a time zone is read as UTC. For whole numbers, say what they count:

```yaml
kind: trades
ts_unit: ms
checks:
  nonpositive_values:
```

## Checks

Each entry under `checks` is the name of a check. Leave it empty to use the defaults, or set:

| Setting | Default | Meaning |
|---|---|---|
| `severity` | `error` | `error`, `warn` or `info`. Only `error` makes the report not ok |
| `params` | the check's defaults | The check's own parameters, listed on [its page](../checks/index.md) |

```yaml
kind: quotes
checks:
  nonpositive_values:
    severity: warn
    params:
      columns: [bid, ask]
```

The same in TOML:

```toml
kind = "quotes"

[checks.nonpositive_values]
severity = "warn"
params = { columns = ["bid", "ask"] }
```

## Sessions

Checks that depend on opening hours read `sessions`. Give an
[`exchange_calendars`](https://github.com/gerrymanoim/exchange_calendars#calendars) code, which
knows the exchange's holidays, half days and clock changes:

```yaml
sessions: XNYS
```

Or write the hours yourself, in local time. More than one span makes a break in the day:

```yaml
sessions:
  timezone: Asia/Tokyo
  hours: ["09:00-11:30", "12:30-15:30"]
  days: [mon, tue, wed, thu, fri]
  holidays: [2026-01-01]
```

Sessions are known from 1900 to 2100, or for as much of that as the exchange's calendar covers. At
any other time the market counts as closed.

## Engines

Checks run on Polars unless you ask for DuckDB, which needs the
[`duckdb` extra](../index.md#install):

```python
import polars as pl

import tickcheck

trades = pl.DataFrame(
    {"ts": ["2026-03-09T13:30:00Z"], "symbol": ["ACME"], "price": [0.0], "size": [100]}
)
config = {"kind": "trades", "checks": {"nonpositive_values": None}}
for backend in ("polars", "duckdb"):
    report = tickcheck.run(trades, config, backend=backend)
    print(report.backend, report.results[0].violations)
```

```text
polars 1
duckdb 1
```

## Mistakes

A config or data that can't be used raises `tickcheck.ConfigError` or `tickcheck.DataError`, both
subclasses of `tickcheck.TickcheckError`. The message says what is wrong and where:

```python
import tickcheck

try:
    tickcheck.load_config({"kind": "trades", "cheks": {}})
except tickcheck.ConfigError as error:
    print(error)
```

```text
config: unknown key 'cheks'
```
