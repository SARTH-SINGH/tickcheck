# duplicate_rows

## What it finds

Rows that repeat an earlier one. They come from messages that were delivered twice, files that
overlap, and downloads that were run again and added to the same table.

Works on trades, quotes, order books and bars.

## Definition

A row is a violation when an earlier row of the same symbol has the same value in every column of
`key`.

- By default the key is every column of the kind: `ts`, `symbol` and the ones listed under
  [the data](../../guide/configuration.md#the-data). Other columns in your data are not looked at.
- The first of several equal rows is fine, and each one after it is reported with the number of that
  first row. They don't have to be next to each other.
- Rows of different symbols are never the same, also when `key` doesn't name `symbol`. Many
  exchanges number the trades of each symbol separately.
- Two missing values count as the same. NaN and infinity count as missing.
- A row that has no value in any column of `key` counts as skipped. So a key of `trade_id` on data
  without trade ids reports nothing.

## Parameters

| Name | Default | Meaning |
|---|---|---|
| `key` | every column | The columns that make a row the same as another of its symbol |

## Example that fails

```python
import polars as pl
import tickcheck

trades = pl.DataFrame(
    {
        "ts": ["2026-03-09T13:30:00Z", "2026-03-09T13:30:01Z", "2026-03-09T13:30:02Z"],
        "symbol": ["ACME", "ACME", "ACME"],
        "price": [101.5, 101.6, 101.5],
        "size": [200, 100, 200],
        "trade_id": ["7001", "7002", "7001"],
    }
)
config = {"kind": "trades", "checks": {"duplicate_rows": {"params": {"key": ["trade_id"]}}}}
result = tickcheck.run(trades, config).results[0]
print(result.status, result.violations)
for sample in result.samples:
    print(sample.row, sample.symbol, sample.message)
```

```text
fail 1
2 ACME same as row 0
```

With the default key this passes, because the times are different.

## Limits

- Two real trades can be equal in every column when the feed has no trade id and coarse times. Give
  a `key` with something that is unique, or set the severity to `warn`.
- The best bid and ask can really change and change back within one time stamp. On a day of real
  quotes from Kraken, 353 of 1.4 million rows were equal to an earlier one for that reason, and not
  because they were sent twice.
- A quote or book level that is sent again with a new time is not a duplicate, because its time is
  part of the default key.

How often it is right on injected errors is on the [scores page](../../scores.md).
