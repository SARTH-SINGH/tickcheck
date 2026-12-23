# stale_quotes

## What it finds

Stretches of open market in which a symbol got no new quote. They come from a connection that
dropped, a feed handler that hung, or a file that is missing a part.

Works on quotes.

## Definition

A quote is a violation when the open-market time since the previous quote of the same symbol is more
than `max_gap`.

- Open-market time counts only while the market is open by the
  [`sessions`](../../guide/configuration.md#sessions) in your config. Nights, weekends, holidays and
  clock changes add nothing. Without `sessions` the market is taken to be always open, so every
  night of a stock exchange would be a gap.
- Only the times in the data count. The time at which you run the check makes no difference.
- A gap of exactly `max_gap` is fine.
- The finding is the quote after the gap. "Previous" means the order of the rows, and a quote that
  is earlier than the one before it is not a gap.
- With `end`, the time from a symbol's last quote to `end` is judged as well. That finding is at the
  last quote. Without `end`, a feed that stops and never comes back is not noticed.
- A quote without a time or a symbol counts as skipped.

## Parameters

| Name | Default | Meaning |
|---|---|---|
| `max_gap` | `60s` | The longest open-market time between two quotes of a symbol that is fine |
| `end` | none | When the recording ended, such as `2026-03-09T20:00:00Z` |

## Example that fails

```python
import polars as pl
import tickcheck

quotes = pl.DataFrame(
    {
        "ts": ["2026-03-06T20:59:50Z", "2026-03-09T13:30:05Z", "2026-03-09T13:35:05Z"],
        "symbol": ["ACME", "ACME", "ACME"],
        "bid": [101.5, 101.7, 101.7],
        "bid_size": [200, 100, 100],
        "ask": [101.6, 101.8, 101.8],
        "ask_size": [300, 300, 300],
    }
)
config = {"kind": "quotes", "sessions": "XNYS", "checks": {"stale_quotes": None}}
result = tickcheck.run(quotes, config).results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.row, sample.symbol, sample.message)
```

```text
fail 1
2 ACME 300 s of open market since the previous quote
```

The weekend before the second quote is fine: only 15 seconds of it were open market.

## Limits

- How long is too long depends on the symbol. A minute suits busy ones. A thinly traded one can be
  quiet for much longer, so check it with a larger `max_gap`.
- A feed that keeps sending the same old price is not noticed, because each quote has a new time.
- The same quote sent again counts as a new one.

How often it is right on injected errors is on the [scores page](../../scores.md).
