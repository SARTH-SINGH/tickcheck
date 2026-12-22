# locked_book

## What it finds

Moments when the best bid equals the best ask. On one exchange the two orders would have traded, so
a locked market often means that an update is missing.

Works on quotes and order books.

## Definition

A quote or snapshot is a violation when its best bid = its best ask.

- What counts as the best bid and ask, which sides are empty, and how a snapshot is reported are the
  same as for [`crossed_book`](crossed_book.md).
- Prices are compared exactly, without any rounding. 0.3 and 0.30000000000000004 are different.
- A bid above the ask is not locked. `crossed_book` reports those.

## Parameters

There are none.

## Example that fails

```python
import polars as pl
import tickcheck

book = pl.DataFrame(
    {
        "ts": ["2026-03-09T13:30:00Z"] * 4,
        "symbol": ["ACME"] * 4,
        "side": ["bid", "bid", "ask", "ask"],
        "price": [101.6, 101.5, 101.6, 101.7],
        "size": [200, 100, 300, 300],
    }
)
report = tickcheck.run(book, {"kind": "book_l2", "checks": {"locked_book": None}})
result = report.results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.row, sample.symbol, sample.message)
```

```text
fail 1
0 ACME bid and ask are both 101.6
```

## Limits

- Quotes that combine several exchanges are often locked without any error. Use the severity `warn`
  or `info` for those.
- An order book must hold full snapshots. Single updates have to be turned into snapshots first.

How often it is right on injected errors is on the [scores page](../../scores.md).
