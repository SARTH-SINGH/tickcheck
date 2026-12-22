# missing_bars

## What it finds

Holes in a series of bars: a lost minute, a lost day, or a symbol that stopped for a week. They
usually come from a download that failed in the middle, or from bars that were built from trades
with a gap in them.

Works on bars. It needs [`sessions`](../../guide/configuration.md#sessions) in the config. Use `24/7`
for a market that never closes.

## Definition

Each session is cut into intervals of the length of a bar, starting at the open. The last one is
shorter when the session doesn't divide evenly. Every interval between the first and the last bar of
a symbol should have a bar. One or more in a row without one are one violation. Its time is the start
of the first missing interval, and the finding says how many are missing and when the next bar is.

- A violation has no row, because the row is what's missing.
- Bars carry the time they start at. One that starts anywhere within an interval fills it.
- The order of the rows and repeated bars don't matter.
- Before the first and after the last bar of a symbol nothing is expected, so a symbol with one bar
  has no holes.
- Clock changes, half days, holidays and lunch breaks come from the sessions. Bars outside any
  session are ignored: they neither fill a hole nor make one.
- Bars are daily when their length is `1d`. There is one for each day with a session, and a lunch
  break doesn't make it two. A daily bar may carry any time from 24 hours before the open to just
  before the close, so midnight and the open both work. The time of a missing one is the open.
- One broken time, such as 1970, makes at most one violation, however many bars would fit in between.
- A bar without a time or a symbol counts as skipped.

## Parameters

| Name | Default | Meaning |
|---|---|---|
| `interval` | the most common one | The length of a bar, such as `1m`, `1h` or `1d`, which is also the longest. By default the most common time from one bar of a symbol to the next, over all symbols |

## Example that fails

```python
import polars as pl
import tickcheck

days = ["2026-11-24", "2026-11-25", "2026-11-30", "2026-12-01", "2026-12-02"]
bars = pl.DataFrame({"ts": days, "symbol": ["ACME"] * len(days), "volume": [1000] * len(days)})
bars = bars.with_columns(pl.lit(101.0).alias(name) for name in ("open", "high", "low", "close"))
config = {"kind": "bars", "sessions": "XNYS", "checks": {"missing_bars": None}}
result = tickcheck.run(bars, config).results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.ts_ns, sample.symbol, sample.message)
```

```text
fail 1
1795789800000000000 ACME 1 bar of 1d is missing, the next is at 2026-11-30T00:00:00.000000000Z
```

Thursday was Thanksgiving, so only the half day on Friday 27 November is missing.

## Limits

- Many sources leave out a bar when nothing was traded. For quiet symbols that is normal and is
  reported all the same.
- Set `interval` when most bars are missing. The most common step is then not the length of a bar.
- Hourly bars that start on the full hour don't fit a session that opens at 09:30, where they are
  expected at 09:30, 10:30 and so on. Write the hours as `09:00-16:00` in `sessions` for those.
- Bars that carry the time they end at look as if the first one of each day was missing. Subtract the
  length of a bar before the check.
- Weekly and monthly bars are longer than a day, and don't work.
- Daily bars don't work with several sessions a day that open on two different UTC dates, such as a
  day and a night session in Tokyo. List only one of them in `sessions`.
- Bars lost before the first or after the last one can't be noticed.

How often it is right on injected errors is on the [scores page](../../scores.md).
