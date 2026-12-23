# outlier_prints

## What it finds

Trades at a price far away from the trades just before them. They come from typing mistakes, a
decimal point in the wrong place, a price of another symbol, and test messages.

Works on trades.

## Definition

A trade is a violation when

abs(`price` - median) > `k` x 1.4826 x max(MAD, `floor` x abs(median))

- The median and the MAD are those of the previous `window` trades of the same symbol. The MAD is
  the median of their distances from the median, a measure of the usual spread that a few wrong
  prices can't disturb. 1.4826 x MAD is the standard deviation when prices are normally distributed.
- The trade itself is not in the window, and no later trade is ever looked at.
- When the price was flat the MAD is 0, and any change at all would be an outlier. `floor` prevents
  that. With the defaults, a price has to be at least 0.89 % away from the median.
- A trade with fewer than `min_trades` before it is not judged. It is still in the window of the
  trades after it.
- An outlier stays in the window of the trades after it. The median hardly moves, so the second of
  two outliers in a row is found too.
- A trade without a price or a symbol counts as skipped and takes no place in the window.

The finding shows the median and the distance that was allowed.

## Parameters

| Name | Default | Meaning |
|---|---|---|
| `window` | `50` | How many earlier trades to compare with |
| `k` | `12.0` | How many times the usual spread a price may be away from the median |
| `floor` | `0.0005` | The least spread to assume, as a share of the median |
| `min_trades` | `20` | How many earlier trades there must be before a trade is judged |

`k` is high on purpose, because real prices jump far more often than normally distributed ones.
`floor` matters even more. In busy markets many trades in a row have almost the same price, so the
spread is close to 0. On a day of real BTC-USD trades, 12 % of the trades on Coinbase would be
reported without a floor, and none are with the defaults. The largest real move that day, on Kraken,
was 0.23 % from the median.

## Example that fails

```python
import polars as pl
import tickcheck

trades = pl.DataFrame(
    {
        "ts": range(1773063000, 1773063042),
        "symbol": ["ACME"] * 42,
        "price": [101.5, 101.6] * 20 + [1015.0, 101.6],
        "size": [100] * 42,
    }
)
config = {"kind": "trades", "ts_unit": "s", "checks": {"outlier_prints": None}}
result = tickcheck.run(trades, config).results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.row, sample.symbol, sample.message)
```

```text
fail 1
40 ACME price 1015.0 is 913.45 from the median 101.55 of the trades before it, 0.90334818 is allowed
```

## Limits

- A real jump, for example on news, looks the same as an error at first. The trades at the new price
  are reported until they fill about half of the window.
- Prices that are wrong by less than about 0.9 % pass with the defaults.
- After a long break, such as a night, the first trades are compared with those from before it.
- For prices below about 1e-307, close to the smallest number a float can hold, Polars and DuckDB
  round the median differently. They can then report different trades.

How often it is right on injected errors is on the [scores page](../../scores.md).
