# price_jump

## What it finds

Bars whose close is far away from the close before it. The usual reason is a stock split that
wasn't applied to the older prices, so the finding names the split that fits. Others are a price in
another currency or unit, and two instruments mixed up under one symbol.

Works on bars.

## Definition

A bar is a violation when the natural logarithm of its close divided by the previous close of the
same symbol is more than `threshold` away from 0:

|ln(close / previous close)| > `threshold`

- Exactly at the threshold is fine.
- "Previous" means the previous bar of the symbol in the order of the input, however long ago it is.
  The first bar of a symbol has none and is fine.
- A bar without a close or a symbol is skipped, and the next one is compared with the bar before it.
- When one of the two closes is zero or negative there is no logarithm, and nothing is reported.
  [`nonpositive_values`](../nonpositive_values.md) finds those.
- A move within 5 % of a common split is reported with its name. `2:1` means two new shares for one
  old, which halves the price, and `1:10` means one new share for ten old. The known ones are 5:4,
  3:2, 5:2, and 2, 3, 4, 5, 6, 7, 8, 10, 15, 20, 25, 30, 40, 50 or 100 to 1 in both directions.

## Parameters

| Name | Default | Meaning |
|---|---|---|
| `threshold` | `0.2` | The largest move that is fine, as a logarithm. 0.2 is about 22 % up or 18 % down |

The default is just below a 5:4 split, the smallest one the check knows.

## Example that fails

```python
import polars as pl
import tickcheck

bars = pl.DataFrame(
    {
        "ts": ["2026-03-09", "2026-03-10", "2026-03-11", "2026-03-12"],
        "symbol": ["ACME", "ACME", "ACME", "ACME"],
        "open": [100.0, 101.0, 50.7, 51.0],
        "high": [102.0, 103.0, 51.5, 69.0],
        "low": [99.0, 100.0, 50.1, 50.5],
        "close": [101.0, 102.0, 51.2, 68.4],
        "volume": [1000, 1100, 2300, 9000],
    }
)
report = tickcheck.run(bars, {"kind": "bars", "checks": {"price_jump": None}})
result = report.results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.row, sample.symbol, sample.message)
```

```text
fail 2
2 ACME close went from 102.0 to 51.2 (x0.502), like a 2:1 split
3 ACME close went from 51.2 to 68.4 (x1.336)
```

## Limits

- It can't tell a split from a real move of the same size. A small company or a coin can halve in a
  day.
- One wrong close is reported twice: once where the price leaves, and once where it comes back.
- A split together with a large move on the same day can stay below the threshold or lose its name.
- The threshold is the same for every symbol. Use a higher one for daily bars of volatile
  instruments.

How often it is right on injected errors is on the [scores page](../../scores.md).
