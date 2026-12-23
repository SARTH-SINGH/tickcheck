# Dagster

Run a config as [asset checks](https://docs.dagster.io/guides/test/asset-checks) in
[Dagster](https://dagster.io), so that each check has its own result next to your asset. It needs the
`dagster` extra:

```bash
pip install "tickcheck[dagster] @ git+https://github.com/broiisapro/tickcheck"
```

## Example

```python
import dagster as dg
import polars as pl

from tickcheck.integrations.dagster import asset_checks


@dg.asset
def trades() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "ts": ["2026-03-09T13:30:00Z", "2026-03-09T13:30:01Z"],
            "symbol": ["ACME", "ACME"],
            "price": [101.5, 0.0],
            "size": [200, 100],
        }
    )


trade_checks = asset_checks(
    trades,
    {
        "kind": "trades",
        "checks": {"monotonic_timestamps": None, "nonpositive_values": {"severity": "warn"}},
    },
)

defs = dg.Definitions(assets=[trades], asset_checks=[trade_checks])
```

Instead of the dictionary you can give the path of a [config file](../guide/configuration.md). A
mistake in the config is an error when Dagster loads your definitions, not first when they run.

`examples/dagster_asset_check.py` in the repository is a version you can run:

```console
$ python examples/dagster_asset_check.py
```

## Options

`asset_checks(asset, config, ...)` takes the asset or its key, the config, and:

| Option | Default | Meaning |
|---|---|---|
| `load` | the asset's value | A function that returns the data, or the path of a Parquet or CSV file |
| `backend` | `"polars"` | `"polars"` or `"duckdb"`, which needs the `duckdb` extra too |
| `blocking` | `False` | Whether assets further down are held back when a check of severity `error` failed |
| `name` | from the asset's key | The name of the step. Give one when an asset has several configs |

An asset that writes a file has no value to check. Say where the file is:

```python
import dagster as dg

from tickcheck.integrations.dagster import asset_checks

bar_checks = asset_checks(
    dg.AssetKey(["market", "bars"]),
    {"kind": "bars", "checks": {"ohlc_consistency": None}},
    load=lambda: "data/bars.parquet",
)
```

## What Dagster shows

| tickcheck | Dagster |
|---|---|
| `pass` | Passed |
| `fail` | Failed, with severity `ERROR` for `error` and `WARN` for `warn` and `info` |
| `skipped`, no row could be judged | Passed. The description says that nothing was judged |
| `error`, the check could not finish | Failed, always with severity `ERROR` |

Each result has the number of violations, of rows checked and of rows skipped as metadata, and up to
20 violations as a table. The checks of one config run in one step, but you can still run just one
of them.

## Limits

- An asset with partitions needs a `load` that returns one table. Dagster gives a check all
  partitions at once, as a dictionary, which tickcheck doesn't take.
- For anything else, write your own asset check and return `check_results(report)` from it. It turns
  a report of `tickcheck.run` into Dagster's results.
