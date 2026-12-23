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
| 0 | No check of severity `error` failed, and every check could finish. Checks may have been skipped |
| 1 | A check of severity `error` failed, or a check could not finish |
| 2 | The config or the data can't be used |

## Skipped checks

A check is `skipped` when it could judge none of the rows: the data has no rows, a column the check
needs is empty or left out, such as `seq` for `sequence_gaps`, or there is nothing to compare with.
**Skipped is not passed, but it doesn't change the exit code.** A run in which every check was
skipped still ends in `OK` and exits with 0. Given a file with a header and nothing else:

```csv
ts,symbol,price,size
```

the command ends in `OK: 1 skipped`, and with seven checks it would end in `OK: 7 skipped`:

```console
$ tickcheck run --config checks.yaml empty.csv
trades, 0 rows, 0 symbols
skipped  nonpositive_values  none of 0 rows could be judged
OK: 1 skipped
```

If an empty or unusable file should stop your pipeline, look at the report as well as the exit code:
`summary.skipped` in the JSON report counts the skipped checks, and `rows` the rows.

## Options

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

Run it without a name to list every check and the kinds of data it works on:

```console
$ tickcheck explain
```

## A first config for your data

`profile` measures your data and prints a config that `tickcheck run` accepts:

```console
$ tickcheck profile trades.csv --kind trades
```

Read it before you rely on it. It describes the data you gave it, whether that data is good or bad.
For checks that need opening hours, add the exchange's calendar with `--sessions XNYS`.
