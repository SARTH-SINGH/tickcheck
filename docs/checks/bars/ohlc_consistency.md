# ohlc_consistency

## What it finds

Bars whose own numbers contradict each other, such as a close above the high. They usually come
from swapped columns, from a correction that reached only some of the prices, or from bars that were
put together from two sources. A negative volume is found too.

Works on bars.

## Definition

A bar is a violation unless all of these hold:

- `low` <= `high`
- `low` <= `open` and `low` <= `close`
- `open` <= `high` and `close` <= `high`
- `volume` >= 0

Details:

- Equal values are fine. A bar with four equal prices or a volume of 0 is a normal quiet bar.
- A bar is reported once. The finding names every rule it breaks, and has all its numbers.
- A rule with a missing value, NaN or infinity isn't judged. The other rules still are. A bar without
  a high, a low and a volume counts as skipped.
- The prices themselves may be zero or negative. That is what
  [`nonpositive_values`](../nonpositive_values.md) is for.

## Parameters

None.

## Example that fails

```python
import polars as pl
import tickcheck

bars = pl.DataFrame(
    {
        "ts": ["2026-03-09T13:30:00Z", "2026-03-09T13:31:00Z", "2026-03-09T13:32:00Z"],
        "symbol": ["ACME", "ACME", "ACME"],
        "open": [101.5, 101.6, 101.4],
        "high": [101.7, 101.6, 101.1],
        "low": [101.4, 101.3, 101.5],
        "close": [101.6, 101.9, 101.2],
        "volume": [1200, 900, -100],
    }
)
report = tickcheck.run(bars, {"kind": "bars", "checks": {"ohlc_consistency": None}})
result = report.results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.row, sample.symbol, sample.message)
```

```text
fail 2
1 ACME close 101.9 is above high 101.6
2 ACME low 101.5 is above high 101.1, low 101.5 is above open 101.4, low 101.5 is above close 101.2, open 101.4 is above high 101.1, close 101.2 is above high 101.1, volume -100.0 is negative
```

## Limits

- A bar can hold and still be wrong, for example when all its prices are ten times too high. Look at
  [`price_jump`](price_jump.md) for that.
- Prices that were rounded one by one can break a rule by the last digit. Such a bar is reported,
  because there is no tolerance.

How often it is right on injected errors is on the [scores page](../../scores.md).
