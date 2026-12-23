# Your own checks

A package can add checks to tickcheck. A config, the command line and the reports treat them like
the checks that come with it.

## Try the example

The repository has a small package with one check, `my_custom_check`, which finds trades that are
too large. Install tickcheck first, as [the home page](../index.md#install) says: the example
depends on it, and it isn't on the package index yet. Then, in the same environment:

```bash
git clone https://github.com/broiisapro/tickcheck
pip install -e tickcheck/examples/custom_check_plugin
```

```console
$ tickcheck explain my_custom_check
my_custom_check
Works on: trades

A trade is a violation when its size is above `max_size`.

This text is what `tickcheck explain my_custom_check` shows.

Parameters and their defaults:
  max_size: 1000000.0
      The largest size that is fine.
```

Save these as `checks.yaml` and `trades.csv`:

```yaml
kind: trades
checks:
  my_custom_check:
    params:
      max_size: 50000
```

```csv
ts,symbol,price,size
2026-03-09T13:30:00Z,ACME,101.5,200
2026-03-09T13:30:01Z,ACME,101.6,900000
```

```console
$ tickcheck run --config checks.yaml trades.csv
trades, 2 rows, 1 symbol, 2026-03-09T13:30:00.000000000Z to 2026-03-09T13:30:01.000000000Z
FAIL     my_custom_check  1 violation in 2 rows
    row 1, ACME, 2026-03-09T13:30:01.000000000Z: size 900000.0 is too large
NOT OK: 1 failed
```

## Write one

Copy [the folder](https://github.com/broiisapro/tickcheck/tree/main/examples/custom_check_plugin)
and change it. A check is a subclass of `tickcheck.checks.base.Check`:

| Part | What it says |
|---|---|
| Docstring | The definition, which `tickcheck explain` prints |
| `name`, `kinds` | What a config calls it, and which kinds of data it works on |
| `fields` | The columns a violation has besides its row, symbol and time |
| `Params` | Its settings. Every one needs a default |
| `needs`, `needs_any` | The columns a row must have to be judged |
| `problem` | Why the settings can't be used on this data, if they can't |
| `lookback` | Which other rows decide about a row, which [data in chunks](streaming.md) relies on |
| `polars`, `duckdb` | The rule, once for each engine. Both must find the same rows |
| `describe` | One violation in words |

tickcheck finds the check by an entry in your package's `pyproject.toml`. The name of the entry must
be the name of the check:

```toml
[project.entry-points."tickcheck.checks"]
my_custom_check = "my_custom_check:MyCustomCheck"
```

## Test it

Run the check on both engines, on data where you know which rows are wrong. The example does this in
`test_my_custom_check.py`. The DuckDB engine needs the `duckdb` extra:

```bash
pip install "tickcheck[duckdb] @ git+https://github.com/broiisapro/tickcheck" pytest
pytest tickcheck/examples/custom_check_plugin
```

## When something is wrong

- If a check can't be loaded, `tickcheck explain` with its name says why. The other checks keep
  working.
- A package can't replace a check that comes with tickcheck. The built-in one is used, with a
  warning.
- Two packages with a check of the same name make that name unusable until one is removed.

The interface of `Check` is not yet part of the [public API](../api.md), so pin the version of
tickcheck your package works with.
