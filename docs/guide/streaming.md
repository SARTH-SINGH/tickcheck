# Data in chunks

When data arrives in pieces, such as a file an hour or a batch from a queue, `Stream` checks each
piece as it comes. Its report is the one `tickcheck.run` would give for all pieces joined into one,
so a problem that crosses from one piece to the next is found too.

```python
import polars as pl

from tickcheck.streaming import Stream

config = {
    "kind": "trades",
    "checks": {"monotonic_timestamps": None, "duplicate_rows": None, "nonpositive_values": None},
}
first = pl.DataFrame(
    {
        "ts": ["2026-03-09T13:30:00Z", "2026-03-09T13:30:02Z"],
        "symbol": ["ACME", "ACME"],
        "price": [101.5, 101.6],
        "size": [200, 100],
    }
)
# Its first trade is a second older than the last one before it.
second = pl.DataFrame(
    {
        "ts": ["2026-03-09T13:30:01Z", "2026-03-09T13:30:03Z"],
        "symbol": ["ACME", "ACME"],
        "price": [101.6, 0.0],
        "size": [50, 300],
    }
)

stream = Stream(config)
for chunk in (first, second):
    stream.add(chunk)
    print(stream.report().summary.outcome)
print(stream.report().to_text(), end="")
```

```text
3 passed
2 failed, 1 passed
trades, 4 rows, 1 symbol, 2026-03-09T13:30:00.000000000Z to 2026-03-09T13:30:03.000000000Z
FAIL     monotonic_timestamps  1 violation in 4 rows
    row 2, ACME, 2026-03-09T13:30:01.000000000Z: 1s before the previous row
pass     duplicate_rows        4 rows
FAIL     nonpositive_values    1 violation in 4 rows
    row 3, ACME, 2026-03-09T13:30:03.000000000Z: price is 0.0
NOT OK: 2 failed, 1 passed
```

## Using it

- `Stream(config, backend="polars")` takes the same config as `tickcheck.run`: a path, a dictionary
  or a `Config`.
- `add()` takes the next chunk, in any form `tickcheck.run` takes, such as a DataFrame or the path
  of a Parquet or CSV file. Add chunks in the order the data arrived: rows are numbered through all
  of them.
- `report()` can be asked for after any chunk, and gives a [`Report`](reports.md) about all chunks
  so far.
- A mistake in the config shows when the stream is made or with the first chunk. A chunk that can't be
  read raises `DataError` and leaves the stream as it was, so you can go on with the next one.
- A column that a chunk doesn't have counts as empty there.

## What stays in memory

Some checks only need a few earlier rows of each symbol. Others have to keep everything, so their
memory grows with the data. A setting can move a check from the first group to the second, as the
last two lines of the table show. The violations found so far are kept too.

| Check | Kept of earlier chunks |
|---|---|
| `monotonic_timestamps` | the last row of each symbol |
| `price_jump` | the last row of each symbol |
| `stale_quotes` | the last row of each symbol |
| `outlier_prints` | the last rows of each symbol, as many as its `window` |
| `sequence_gaps` | the last row of each symbol and channel |
| `nonpositive_values` | nothing |
| `ohlc_consistency` | nothing |
| `out_of_session` | nothing |
| `timestamp_resolution` | nothing |
| `crossed_book` | all rows |
| `duplicate_rows` | all rows |
| `locked_book` | all rows |
| `missing_bars` | all rows |
| `stale_quotes` with `end` | all rows |
| `timestamp_resolution` with `expected_unit` | all rows |

All rows are kept once, however many checks need them. `stream.rows_kept` says how many rows are
held. For a stream that never ends, leave out the checks and settings that keep all rows, or start a new `Stream`
for each day.

A new `Stream` knows nothing of the one before it, so a problem across that border isn't found.
