# nonpositive_values

## What it finds

Prices and sizes that are zero or negative. They usually come from a field that was missing and
got filled with 0, a cancelled trade that was sent as a negative size, or a number that overflowed.

Works on trades, quotes, order books and bars.

## Definition

A row is a violation when any of the chosen columns is <= 0.

- By default the columns are every price and size of the data: `price` and `size` for trades and
  order books, `bid`, `bid_size`, `ask` and `ask_size` for quotes, and `open`, `high`, `low` and
  `close` for bars. The volume of a bar is left out, because a bar without trades is normal.
- In an order book a `size` of 0 is fine, because it means that the level is empty. A negative one
  is still a violation.
- A row is reported once, with the first bad column in the order above.
- A missing value, NaN and infinity are not violations, and they don't hide a bad value in another
  column. A row where every chosen column is missing counts as skipped.

## Parameters

| Name | Default | Meaning |
|---|---|---|
| `columns` | every price and size | The columns to look at. Any numeric column of the data's kind, `volume` included |

## Example that fails

```python
import polars as pl
import tickcheck

trades = pl.DataFrame(
    {
        "ts": ["2026-03-09T13:30:00Z", "2026-03-09T13:30:01Z", "2026-03-09T13:30:02Z"],
        "symbol": ["ACME", "ACME", "ACME"],
        "price": [101.5, 0.0, 101.6],
        "size": [200, 100, -50],
    }
)
report = tickcheck.run(trades, {"kind": "trades", "checks": {"nonpositive_values": None}})
result = report.results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.row, sample.symbol, sample.message)
```

```text
fail 2
1 ACME price is 0.0
2 ACME size is -50.0
```

## Limits

- Some prices really are zero or negative: spreads, some power and oil contracts, and interest
  rates. Choose `columns` without the price for those.
- A wrong price that is positive passes. Look at `outlier_prints` for that.

How often it is right on injected errors is on the [scores page](../scores.md).
