# timestamp_resolution

## What it finds

Times that were read in the wrong unit, such as milliseconds stored as nanoseconds, and times that
lost their precision on the way.

Works on trades, quotes, order books and bars.

## Definition

There are two rules. The second one is off by default.

**Not plausible.** A row is a violation when its `ts` is before `earliest` or after `latest`. Both
limits themselves are fine.

- The finding names the unit that would put the time between the limits, if there is one. For that,
  the number in your data is read again as days, seconds, milliseconds, microseconds and
  nanoseconds.
- A real time that is read in too fine a unit almost always ends up in 1970, which is why
  `earliest` is the start of 1971.

**Too coarse.** With `expected_unit`, there is one violation for the whole data when every plausible
time is a whole number of a longer unit. If you expect `ms` and all times are whole seconds, the
part after the seconds got lost.

- It is reported at the first row with a plausible time, and names the longest unit that fits.
- One time that is more precise is enough to pass.

A row without a time counts as skipped.

## Parameters

| Name | Default | Meaning |
|---|---|---|
| `earliest` | `1971-01-01` | Times before this are not plausible |
| `latest` | `2100-01-01` | Times after this are not plausible |
| `expected_unit` | none | The precision the times should have: `d`, `s`, `ms`, `us` or `ns` |

## Example that fails

```python
import polars as pl
import tickcheck

trades = pl.DataFrame(
    {
        "ts": [1773063000000000000, 1773063001000, 1773063002000000000],
        "symbol": ["ACME", "ACME", "ACME"],
        "price": [101.5, 101.6, 101.6],
        "size": [200, 100, 50],
    }
)
config = {
    "kind": "trades",
    "ts_unit": "ns",
    "checks": {"timestamp_resolution": {"params": {"expected_unit": "us"}}},
}
result = tickcheck.run(trades, config).results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.row, sample.symbol, sample.message)
```

```text
fail 2
0 ACME every time in the data is a whole number of s
1 ACME 1970-01-01T00:29:33.063001000Z is not plausible, but it is if ts counts ms
```

## Limits

- Prices from before 1971 are real for some daily data. Set `earliest` for those.
- Numbers read in too coarse a unit, such as nanoseconds read as seconds, are mostly too large for a
  time at all. They are refused with an error before any check runs.
- A time that is wrong by hours, as after a mix-up of time zones, is still plausible. Look at
  `out_of_session` for that.
- `expected_unit` looks at all symbols together. One precise feed hides a coarse one, so check
  feeds separately.

How often it is right on injected errors is on the [scores page](../../scores.md).
