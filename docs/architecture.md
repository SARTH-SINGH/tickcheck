# Architecture

This page is for people who want to change tickcheck or understand why it gives the answers it
gives. To use it you don't need any of this.

## From data to report

```mermaid
flowchart TD
    input["DataFrame, LazyFrame, Parquet, CSV or DuckDB relation"] --> normalize
    config["Config: YAML, TOML or a dict"] --> normalize
    normalize["normalize: one table shape"] --> runner
    sessions["sessions: when the market is open"] --> runner
    runner["runner: picks the rows a check can judge"] --> polars["check, in Polars"]
    runner --> duckdb["check, in DuckDB"]
    polars --> violations["violations: one table shape"]
    duckdb --> violations
    violations --> report["report: counts, samples, status, JSON"]
```

A run uses one engine, Polars or DuckDB. The other one would give the same report, and the test
suite holds it to that.

## The parts

| Module | What it does |
|---|---|
| `tickcheck/model.py` | The kinds of data, their columns, and the errors |
| `tickcheck/config.py` | Reads and validates a config, and names every mistake in it |
| `tickcheck/normalize.py` | The only place that knows about input types, time units, time zones and NaN |
| `tickcheck/sessions.py` | The only place that knows about exchange calendars |
| `tickcheck/params.py` | Parameter types that checks share, such as lengths of time |
| `tickcheck/checks/` | One module for each check, with both engines side by side |
| `tickcheck/runner.py` | Runs the checks and turns their violations into results |
| `tickcheck/streaming.py` | Runs the checks on data that arrives in chunks |
| `tickcheck/report.py` | The report, and its JSON and text forms |
| `tickcheck/html.py` | The report as one HTML page, from `tickcheck/templates/` |
| `tickcheck/profile.py` | Suggests a config, with limits measured from the data |
| `tickcheck/cli.py` | The command line |
| `tickcheck/pytest_plugin.py` | The assertion for tests |
| `tickcheck/synth/` | Clean data, injected errors, and labels that say where the errors are |

## The normalized table

Every check sees the same columns, whatever the input was.

- `row` is the position in the input, from 0. "The previous row" always means the order of the
  input, never the order of the times.
- `ts_ns` is the time in nanoseconds since 1970 UTC, as a 64-bit whole number. Both engines have
  timestamp types, but their units and time zones behave differently. Whole numbers don't.
- `symbol`, and then the columns of the kind.

NaN and infinity become null, because the engines sort and compare them by different rules. A time
that doesn't fit in 64 bits is refused, because both engines can turn it into another time without
an error.

DuckDB reads Parquet files itself. Everything else, and Parquet files that DuckDB would read
differently, is prepared by Polars and handed over. So there is never a second reading to disagree
with the first.

## A check

A check is a subclass of `Check` in `tickcheck/checks/base.py`. Its module lists it in `CHECKS`, and
the registry finds it from there. It has:

- `name`, `kinds`, and `Params`, a model where every parameter has a default and a description
- `needs` and `needs_any`: the columns without which it can't judge a row
- `polars` and `duckdb`: the rule, once for each engine
- `fields` and `describe`: what a violation says besides its row, and how it reads as a sentence
- `lookback`: which other rows decide about a row, so that data can be checked in chunks
- `problem`: why its parameters don't fit the data, if they don't

The two engines return only violations: `row`, `symbol`, `ts_ns` and the check's own `fields`.
Skipping, counting, sorting and sampling happen once, in the runner. That turns "the same result on
both engines" into "these two tables are equal", floats included.

`tickcheck/checks/nonpositive.py` is the shortest example.

Another package can add a check too, with an entry point in the group `tickcheck.checks`.
`examples/custom_check_plugin/` is a complete one. A plugin is imported when its check is asked for,
or when all checks are listed. If that fails, only its own check is missing, and asking for it says
why. It can't replace a check of the library.

## Rows a check can't judge

A missing value is never a violation. The runner takes out the rows that lack a value the check
needs and counts them as skipped. When nothing is left, the status is `skipped` and not `pass`, so
an empty column can't look healthy.

## Sessions

`SessionTable` holds one row for each session: when it opens, when it closes, and how long the
market had been open before it. The open time between two moments is then two lookups and a
subtraction, through nights, holidays, lunch breaks and clock changes. `join_polars` and `join_sql`
do the lookup in each engine, and no check does its own.

Sessions are known from 1900 to 2100, or for as much of that as the exchange's calendar covers.
Tokyo's, for example, starts in 1997. At any other time the market counts as closed. One broken
time in the data therefore doesn't end the run, and the other checks still give their results.

## Data in chunks

`Stream` in `tickcheck/streaming.py` takes data in chunks. After any number of them, its report is
the one `run` gives for all of them in one piece. No check has code for that. It names the rows it
needs in `lookback`, and gets them together with the new ones:

| `lookback` | What decides about a row | What is kept |
|---|---|---|
| `Rows` | A fixed number of rows before it, of the same symbol or another group | Those rows |
| `Keys` | All rows with the same values in some columns | All data |
| `Everything` | The data as a whole, so the check runs when the report is made | All data |

With `Keys`, a new row can also change what was found in an earlier one. A snapshot of an order book
may start in one chunk and end in the next, for example. So the findings of all rows that share a
key with a new row are replaced.

The kept rows are Polars tables for both engines, so there is one way of keeping them and not two.

## How equality is tested

- `tests/test_parity.py` runs every check on messy fixed data and on generated tables, with both
  engines, and compares the results exactly.
- It also fails when a check never finds anything in that data. Two empty tables are equal too, so
  equality alone would prove nothing.

- `tests/test_streaming_equivalence.py` cuts data into chunks and compares the report with the one
  for the whole, for every check. It also makes each `lookback` too small and expects a difference.

## How precision and recall are measured

`generate` in `tickcheck/synth/` makes clean data, damages it at known places and returns labels.
It may not import the checks or the sessions, and a test enforces that: shared code would let a
mistake cancel itself out. For every check, clean data must give no violations, and data with every
kind of error in it must give exactly the labels.

## Choices, and what else was possible

| Choice | Instead of | Because |
|---|---|---|
| Checks return violations | A full result from each engine | Counting and sorting would exist twice for every check, and could differ |
| Whole nanoseconds | Timestamp types | Units and time zones behave differently in the two engines |
| Only earlier rows decide | Windows around a row, slightly better at outliers | Those can't work on data that is still arriving |
| Order book data is full snapshots | Rebuilding a book from single updates | That needs a loop over every update, which neither engine does well |
