# Pandera

Use tickcheck's checks inside a [Pandera](https://pandera.readthedocs.io) schema for Polars, next to
the rules you already have. It needs the `pandera` extra:

```bash
pip install "tickcheck[pandera] @ git+https://github.com/broiisapro/tickcheck"
```

## Example

```python
import pandera.polars as pa
import polars as pl

from tickcheck.integrations.pandera import schema_checks

schema = pa.DataFrameSchema(
    {"symbol": pa.Column(str), "volume": pa.Column(int, pa.Check.ge(0))},
    checks=schema_checks({"kind": "bars", "checks": {"ohlc_consistency": None}}),
)
bars = pl.DataFrame(
    {
        "ts": ["2026-03-09T13:30:00Z", "2026-03-09T13:31:00Z"],
        "symbol": ["ACME", "ACME"],
        "open": [101.5, 101.6],
        "high": [101.7, 101.6],
        "low": [101.4, 101.3],
        "close": [101.6, 101.9],
        "volume": [1200, 900],
    }
)
try:
    schema.validate(bars, lazy=True)
except pa.errors.SchemaErrors as error:
    print(error.failure_cases.select("check", "index").rows())
```

```text
[('ohlc_consistency', 1)]
```

`index` is the row, counted from 0. Every row with a violation is listed.

`schema_checks` takes a [config](../guide/configuration.md) as a dictionary or as the path of a file,
and returns one Pandera check for each check in it. A mistake in the config is an error right there.

## Severity

A check of severity `error` fails the validation. With `warn` or `info`, Pandera gives a
`SchemaWarning` with the first rows, and the validation passes. A check that can't run, for example
because a column isn't there, always fails.

## Limits

- **Pandera doesn't run checks on a `LazyFrame`** unless you ask for it, and doesn't tell you. It then
  only looks at the names and types of the columns. Pass a `DataFrame`, or set the environment
  variable `PANDERA_VALIDATION_DEPTH` to `SCHEMA_AND_DATA`.
- `missing_bars` is about rows that aren't there, so it fails without naming any. `tickcheck.run`
  says which bars are missing.
- The error has the values of a row but not tickcheck's message about them. That is in the report of
  `tickcheck.run` as well.
- Each check reads the data again. With many checks on a large table, `tickcheck.run` is faster.
- The checks run on Polars. They don't work in a schema for pandas.
