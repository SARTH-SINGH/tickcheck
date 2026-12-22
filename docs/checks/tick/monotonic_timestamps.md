# monotonic_timestamps

## What it finds

Rows whose time is before the time of the row in front of them. They come from messages that
arrived late, files that were joined in the wrong order, and clocks that were set back.

Works on trades, quotes, order books and bars.

## Definition

A row is a violation when its `ts` is before the `ts` of the previous row of the same symbol. With
`strict`, the same `ts` is a violation too.

- "Previous" means the order of the rows in your data. Nothing is sorted first.
- Only the row that steps back is reported. In 10, 20, 5, 6 that is the 5. The 6 is after the 5, so
  it is fine, although it is still before the 20.
- Symbols are compared only with themselves, so they may be mixed in any way.
- A row without a time or a symbol counts as skipped. The row after it is compared with the one
  before it.

## Parameters

| Name | Default | Meaning |
|---|---|---|
| `strict` | `false` | Also report a row at the same time as the previous one |

## Example that fails

```python
import polars as pl
import tickcheck

trades = pl.DataFrame(
    {
        "ts": ["2026-03-09T13:30:00Z", "2026-03-09T13:30:02Z", "2026-03-09T13:30:01.5Z"],
        "symbol": ["ACME", "ACME", "ACME"],
        "price": [101.5, 101.6, 101.6],
        "size": [200, 100, 50],
    }
)
report = tickcheck.run(trades, {"kind": "trades", "checks": {"monotonic_timestamps": None}})
result = report.results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.row, sample.symbol, sample.message)
```

```text
fail 1
2 ACME 500ms before the previous row
```

## Limits

- One row with a time far in the future is not reported itself. The row after it is, because that is
  the one that steps back.
- `strict` is of no use on an order book, where all rows of a snapshot share one time. Many feeds
  also send several trades at the same time, so expect findings there.

How often it is right on injected errors is on the [scores page](../../scores.md).
