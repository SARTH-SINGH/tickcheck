# In a pipeline

tickcheck can stop a pipeline when its data is bad. Save these two files to follow along:

```yaml
kind: trades
checks:
  monotonic_timestamps:
  nonpositive_values:
```

```csv
ts,symbol,price,size
2026-03-09T13:30:00Z,ACME,101.5,200
2026-03-09T13:30:01Z,ACME,0.0,100
2026-03-09T13:30:02Z,ACME,101.6,50
```

Call the first `checks.yaml` and the second `trades.csv`.

## As a step

The command exits with 1 when a check of severity `error` found something, or a check could not
finish, so the steps after it don't run. It exits with 2 when the config or the data can't be used.

```console
$ tickcheck run --config checks.yaml trades.csv --json report.json
trades, 3 rows, 1 symbol, 2026-03-09T13:30:00.000000000Z to 2026-03-09T13:30:02.000000000Z
pass     monotonic_timestamps  3 rows
FAIL     nonpositive_values    1 violation in 3 rows
    row 1, ACME, 2026-03-09T13:30:01.000000000Z: price is 0.0
NOT OK: 1 failed, 1 passed
```

## Acting on the report

The JSON report reads back into the same object that `tickcheck.run` returns:

```python
from tickcheck import read_report

report = read_report("report.json")
for result in report.results:
    if result.status != "pass":
        places = ", ".join(str(sample.row) for sample in result.samples)
        print(f"{result.check}: {result.status}, rows {places}")
```

```text
nonpositive_values: fail, rows 1
```

## Tools

- **pytest:** [an assertion for your tests](reports.md#in-tests).
- **Dagster:** [each check as an asset check](../integrations/dagster.md).
- **Pandera:** [the checks inside a schema](../integrations/pandera.md).
- **Data that arrives in pieces:** [`Stream`](streaming.md).
