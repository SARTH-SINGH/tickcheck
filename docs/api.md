# Public API and versions

This page says what you can build on, and what a new version may change.

## What is public

### Python

Everything in `tickcheck.__all__`:

| Name | What it is |
|---|---|
| `run` | Runs the checks of a config on your data and returns a report |
| `load_config` | Reads a config from a file or a dictionary |
| `read_report` | Reads a JSON report back |
| `Config` | A config |
| `Report` | The outcome of a run: its fields as in the JSON report, and `exit_code`, `to_text()`, `to_html()` and `to_json()` |
| `CheckResult` | What one check found |
| `Sample` | One violation in a report |
| `TickcheckError` | The base of the errors you can fix |
| `ConfigError` | A config that can't be used |
| `DataError` | Data that can't be used |
| `__version__` | The version, as text |

Besides these: `tickcheck.pytest_plugin.assert_tickcheck` with the pytest fixture of the same name,
and `tickcheck.profile.suggest`.

For [data that arrives in chunks](guide/streaming.md), `Stream`, at `tickcheck.streaming.Stream`:
`add()` takes the next chunk, `report()` gives what `run` would give for all chunks in one piece,
and `rows_kept` says how many rows are held in memory.

For pipeline tools, each needing the extra of the same name:

| Name | What it is |
|---|---|
| `tickcheck.integrations.dagster.asset_checks` | A config as [Dagster](integrations/dagster.md) asset checks |
| `tickcheck.integrations.dagster.check_results` | A report as Dagster check results |
| `tickcheck.integrations.pandera.schema_checks` | A config as checks of a [Pandera](integrations/pandera.md) schema |

### Command line

| Command | Options |
|---|---|
| `tickcheck run` | `--config`, `--backend`, `--json`, `--html` |
| `tickcheck profile` | `--config`, `--kind`, `--sessions` |
| `tickcheck explain` | none |

`tickcheck --version` shows the version. The exit codes are part of the interface: 0 when no check of
severity `error` failed and every check could finish, 1 otherwise, and 2 when the config or the data
can't be used.

### Files

- **Configs:** the keys, the names of the checks, the names of their parameters and the severities.
- **JSON reports:** `schema_version` 1. Fields may be added. Removing one or changing what it means
  needs a new schema version.
- **Checks:** what each one counts as a violation, as written on [its page](checks/index.md).

Polars and DuckDB give the same results. A difference between them is a bug.

## What is not public

These may change in any release:

- every other module and name, such as `tickcheck.runner`, `tickcheck.normalize` and
  `tickcheck.checks`;
- `tickcheck.synth`, the generator of test data, including `python -m tickcheck.synth`;
- the layout of the text and HTML reports, and the wording of messages;
- the limits that `tickcheck profile` suggests.

## Versions

tickcheck follows [semantic versioning](https://semver.org). Before 1.0.0, any release may change
anything. From 1.0.0 on:

| Release | May contain |
|---|---|
| Major, such as 2.0.0 | Something public removed or renamed, another meaning for an exit code, a new report schema, a check that now asks a different question |
| Minor, such as 1.1.0 | New checks, parameters, options and report fields; a changed default; dropping a Python version that no longer gets security fixes |
| Patch, such as 1.0.1 | Fixes, including a check that now finds what its definition says it should, or no longer finds what it shouldn't |

Something that is going to be removed is first marked as deprecated in a minor release, and warns
when it is used.

A changed default or a fixed check can change what is found in the same data. To keep results steady,
pin the version you use and write down the parameters that matter to you. The
[changelog](https://github.com/broiisapro/tickcheck/blob/main/CHANGELOG.md) lists what changed.
