# out_of_session

## What it finds

Trades at a time when the exchange was closed: before the open, after the close, in a lunch break,
on a weekend or on a holiday. They usually come from a wrong time zone, from an offset that didn't
follow a clock change, or from early and late trading that got into data for the main session.

Works on trades. It needs [`sessions`](../../guide/configuration.md#sessions) in the config.

## Definition

A trade is a violation unless there is a session with

open <= time < close

- Exactly at the open is inside. Exactly at the close is outside, unless `include_close` is on.
- Opening hours are local. The sessions follow clock changes, half days and holidays of the
  exchange, so the same UTC time can be inside on one day and outside on another.
- A lunch break splits a day in two sessions, and `include_close` counts for both.
- A time that the exchange's calendar doesn't cover, such as one in 1970, is outside.
- A trade without a time counts as skipped.
- On a market that never closes nothing can be outside, so leave the check out there.

## Parameters

| Name | Default | Meaning |
|---|---|---|
| `include_close` | `false` | Whether a trade exactly at the close is fine, as the closing print of an auction may be |

## Example that fails

New York changed its clocks on 8 March 2026. On the Friday before, 13:45 UTC was before the open,
and on the Monday after it was not.

```python
import polars as pl
import tickcheck

trades = pl.DataFrame(
    {
        "ts": ["2026-03-06T13:45:00Z", "2026-03-09T13:45:00Z", "2026-03-09T20:00:00Z"],
        "symbol": ["ACME", "ACME", "ACME"],
        "price": [101.5, 101.7, 101.6],
        "size": [200, 100, 5000],
    }
)
config = {"kind": "trades", "sessions": "XNYS", "checks": {"out_of_session": None}}
result = tickcheck.run(trades, config).results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.row, sample.symbol, sample.message)
```

```text
fail 2
0 ACME the market closed at 2026-03-05T21:00:00.000000000Z and had not opened again
2 ACME the market closed at 2026-03-09T20:00:00.000000000Z and had not opened again
```

## Limits

- Closing auctions are often printed a few seconds or minutes after the close. `include_close` allows
  only the exact time. Write your own hours, such as `09:30-16:10`, if you want to keep those trades.
- For data with early and late trading, write the longer hours in `sessions`, such as `04:00-20:00`.
- Trading that was halted or that started late on one day isn't in the calendar.

How often it is right on injected errors is on the [scores page](../../scores.md).
