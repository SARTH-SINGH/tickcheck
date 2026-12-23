# Precision and recall

<!-- Written by docs/_scores.py. Don't edit it by hand. -->

**These are errors put into generated data on purpose, not errors found in real data.**

For each kind of data, `tickcheck.synth` makes about 100,000 rows of clean data and then damages
them, keeping a list of the rows it damaged. Every check runs with its default parameters and the
opening hours of US stocks (`XNYS`). This is done 5 times, with a different random seed
each time.

- **Precision** is the share of the rows a check reported that had an error put into them.
- **Recall** is the share of the rows with an error that the check reported.

Each score is the lowest of the 5 runs. The two counts are totals over all of them.

| Check | Data | Errors put in | Rows reported | Precision | Recall |
|---|---|---|---|---|---|
| `crossed_book` | book_l2 | 20 | 20 | 1.000 | 1.000 |
| `crossed_book` | quotes | 20 | 20 | 1.000 | 1.000 |
| `duplicate_rows` | bars | 20 | 20 | 1.000 | 1.000 |
| `duplicate_rows` | book_l2 | 20 | 20 | 1.000 | 1.000 |
| `duplicate_rows` | quotes | 20 | 20 | 1.000 | 1.000 |
| `duplicate_rows` | trades | 20 | 20 | 1.000 | 1.000 |
| `locked_book` | book_l2 | 20 | 20 | 1.000 | 1.000 |
| `locked_book` | quotes | 20 | 20 | 1.000 | 1.000 |
| `missing_bars` | bars | 40 | 40 | 1.000 | 1.000 |
| `monotonic_timestamps` | bars | 40 | 40 | 1.000 | 1.000 |
| `monotonic_timestamps` | book_l2 | 40 | 40 | 1.000 | 1.000 |
| `monotonic_timestamps` | quotes | 40 | 40 | 1.000 | 1.000 |
| `monotonic_timestamps` | trades | 60 | 60 | 1.000 | 1.000 |
| `nonpositive_values` | bars | 20 | 20 | 1.000 | 1.000 |
| `nonpositive_values` | book_l2 | 20 | 20 | 1.000 | 1.000 |
| `nonpositive_values` | quotes | 20 | 20 | 1.000 | 1.000 |
| `nonpositive_values` | trades | 20 | 20 | 1.000 | 1.000 |
| `ohlc_consistency` | bars | 20 | 20 | 1.000 | 1.000 |
| `out_of_session` | trades | 40 | 40 | 1.000 | 1.000 |
| `outlier_prints` | trades | 35 | 35 | 1.000 | 1.000 |
| `price_jump` | bars | 40 | 40 | 1.000 | 1.000 |
| `sequence_gaps` | book_l2 | 20 | 20 | 1.000 | 1.000 |
| `sequence_gaps` | quotes | 60 | 60 | 1.000 | 1.000 |
| `sequence_gaps` | trades | 20 | 20 | 1.000 | 1.000 |
| `stale_quotes` | quotes | 40 | 40 | 1.000 | 1.000 |
| `timestamp_resolution` | bars | 20 | 20 | 1.000 | 1.000 |
| `timestamp_resolution` | book_l2 | 20 | 20 | 1.000 | 1.000 |
| `timestamp_resolution` | quotes | 20 | 20 | 1.000 | 1.000 |
| `timestamp_resolution` | trades | 20 | 20 | 1.000 | 1.000 |

## What these numbers don't say

- How often real data is wrong.
- Whether a finding on real data matters. The defaults may be noisy on a market that doesn't look
  like the generated one.
- How a check does on an error of a shape the generator doesn't make. The checks and the errors come
  from the same project, so a score of 1.000 says that a check does what its definition says.

## Measure them again

From a clone of the repository:

```bash
uv run python docs/_scores.py --check
```

It runs everything above and fails if this page or the table in the README no longer matches.
