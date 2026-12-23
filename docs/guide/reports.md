# Command line and reports

The examples on this page use a file `trades.csv` with two bad rows:

```csv
ts,symbol,price,size
2026-03-09T13:30:00Z,ACME,101.5,200
2026-03-09T13:30:01Z,ACME,0,100
2026-03-09T13:30:02Z,ACME,101.6,-50
```

and this `checks.yaml`:

```yaml
kind: trades
checks:
  nonpositive_values:
```

## Check files

```console
$ tickcheck run --config checks.yaml trades.csv
trades, 3 rows, 1 symbol, 2026-03-09T13:30:00.000000000Z to 2026-03-09T13:30:02.000000000Z
FAIL     nonpositive_values  2 violations in 3 rows
    row 1, ACME, 2026-03-09T13:30:01.000000000Z: price is 0.0
    row 2, ACME, 2026-03-09T13:30:02.000000000Z: size is -50.0
NOT OK: 1 failed
```

Several files, or a pattern such as `"trades/*.parquet"`, are read as one table. The command ends
with an exit code that a script can act on:

| Exit code | Meaning |
|---|---|
| 0 | The data is fine |
| 1 | A check of severity `error` failed, or a check could not finish |
| 2 | The config or the data can't be used |

`--backend duckdb` runs the checks on DuckDB. `--html report.html` also writes the report as a page,
and `--json report.json` as JSON.

## Reports

The HTML report is one file. It runs no script and loads nothing, so you can mail it or keep it with
a build.

The JSON report has a `schema_version`, so a program that reads it knows what to expect. In Python,
`tickcheck.read_report` reads it back. A report from `tickcheck.run` has `to_text()`, `to_html()` and
`to_json()`.

## In tests

`assert_tickcheck` fails a pytest test when the report isn't ok, and shows what was found:

```python
from tickcheck.pytest_plugin import assert_tickcheck


def test_trades():
    assert_tickcheck("trades.csv", "checks.yaml")
```

pytest also offers it as a fixture of the same name, without the import. A check of severity `warn`
or `info` never fails the test.

## Settings of a check

`explain` says what a check looks for, and lists its parameters with their defaults:

```console
$ tickcheck explain nonpositive_values
```

## A first config for your data

`profile` measures your data and prints a config that `tickcheck run` accepts:

```console
$ tickcheck profile trades.csv --kind trades
```

Read it before you rely on it. It describes the data you gave it, whether that data is good or bad.
For checks that need opening hours, add the exchange's calendar with `--sessions XNYS`.
