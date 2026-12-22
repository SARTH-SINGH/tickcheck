# crossed_book

## What it finds

Moments when the best bid is above the best ask. On one exchange such orders would have traded with
each other, so it usually means that an update was lost or that the two sides are from different
times.

Works on quotes and order books.

## Definition

A quote or snapshot is a violation when its best bid > its best ask.

- A quote is one row, with its own `bid` and `ask`. A side with a size of 0 or less is empty, and
  the quote is then fine. If a size is missing, the price still counts.
- An order book snapshot is all rows with the same symbol and time. Its best bid is the highest
  price on the bid side and its best ask the lowest on the ask side, using only levels with a size
  above 0.
- A snapshot is reported once, at its first row in the data.
- A snapshot or quote with only one side is fine.
- Equal prices are not crossed. [`locked_book`](locked_book.md) reports those.
- A quote without a bid or an ask counts as skipped, and so does a book row that lacks its time,
  symbol, side, price or size.

## Parameters

There are none.

## Example that fails

```python
import polars as pl
import tickcheck

quotes = pl.DataFrame(
    {
        "ts": ["2026-03-09T13:30:00Z", "2026-03-09T13:30:01Z"],
        "symbol": ["ACME", "ACME"],
        "bid": [101.5, 101.7],
        "bid_size": [200, 100],
        "ask": [101.6, 101.6],
        "ask_size": [300, 300],
    }
)
report = tickcheck.run(quotes, {"kind": "quotes", "checks": {"crossed_book": None}})
result = report.results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.row, sample.symbol, sample.message)
```

```text
fail 1
1 ACME bid 101.7 is above ask 101.6
```

## Limits

- Quotes that combine several exchanges can be crossed for a moment without any error, because the
  exchanges don't update at the same time. Use the severity `warn` for those.
- Books can also really cross in an auction, before the open and at the close.
- An order book must hold full snapshots. Single updates have to be turned into snapshots first.

How often it is right on injected errors is on the [scores page](../../scores.md).
