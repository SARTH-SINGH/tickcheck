# sequence_gaps

## What it finds

Messages that are missing. Feeds number their messages, so a jump in the numbers means that
something was lost between the exchange and your file.

Works on trades, quotes and order books.

## Definition

A row is a violation when its `seq` is greater than the previous `seq` + 1, where "previous" is the
previous row with the same symbol and channel.

- The finding is the row after the gap. It says which number was expected, which was received, and
  how many are missing.
- A number that repeats or goes back is not a gap. Counting goes on from it, so 5, 3, 6 is a gap
  before the 6, where 4 was expected.
- Rows without a channel count as one channel of their own.
- The rows of an order book snapshot may share one number.
- A row without a `seq` or a symbol counts as skipped, and the ones around it are compared with each
  other. Without any `seq` in the data the whole check is skipped, not passed.
- Numbers are compared as whole numbers of 64 bits, so large ones stay exact.

## Parameters

There are none.

## Example that fails

```python
import polars as pl
import tickcheck

trades = pl.DataFrame(
    {
        "ts": ["2026-03-09T13:30:00Z", "2026-03-09T13:30:01Z", "2026-03-09T13:30:02Z"],
        "symbol": ["ACME", "ACME", "ACME"],
        "price": [101.5, 101.6, 101.6],
        "size": [200, 100, 50],
        "seq": [101, 102, 105],
    }
)
report = tickcheck.run(trades, {"kind": "trades", "checks": {"sequence_gaps": None}})
result = report.results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.row, sample.symbol, sample.message)
```

```text
fail 1
2 ACME expected 103, received 105 (2 missing)
```

## Limits

- It needs numbers that count up by one for each symbol and channel. Some exchanges use one counter
  for all symbols. Then every symbol seems to have gaps, and this check can't be used.
- Messages lost at the very start or end can't be seen, and neither can a feed that starts counting
  again from a lower number.

How often it is right on injected errors is on the [scores page](../../scores.md).
