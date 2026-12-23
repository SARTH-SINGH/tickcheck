# Changelog

All notable changes to this project. Versions follow [semantic versioning](https://semver.org).

## Unreleased

### Added

- Add data kinds, result models and errors
- Load configs from YAML and TOML and name every mistake
- Normalize every input to one table on both engines
- Add trading sessions from exchange calendars or custom hours
- Add exact parameter types for lengths of time and moments
- Add the check interface, runner and nonpositive_values
- Generate clean market data and injected errors with labels
- Add scripts that score a report and compare two
- Give the report its own module and a fixed JSON form
- Leave room for five injectors that trip the same check
- Show a report as text and as one HTML page
- Add assert_tickcheck for pytest
- Add the tickcheck command with run and explain
- Find trades while the exchange is closed
- Find holes in series of bars
- Find bars whose own numbers contradict each other
- Find price jumps between bars and name the split that fits
- Suggest a config from the data with tickcheck profile
- Find rows that step back in time and rows that repeat
- Find gaps in sequence numbers
- Find crossed and locked books
- Add a downloader for the examples that keeps only whole files
- Add examples that check real trades, quotes and candles
- Check candle consistency and price jumps in the bar example
- Find stretches of open market without a quote
- Find times in the wrong unit or with lost precision
- Find trades far away from the ones before them
- Run every check in the example configs
- Check data in chunks with the same result as for the whole
- Run a config as Dagster asset checks
- Use the checks inside a Pandera schema for Polars
- Find checks from other packages

### Fixed

- Ship the py.typed marker so type checkers use the annotations
- Keep running when a time is outside the exchange's calendar
- Ignore empty lines at the end of a CSV file
- Find the same outliers on both engines near the largest float
- Write lengths of time in seconds, and keep rows and symbols on one line
- Write long lengths of time in days, hours and minutes
- Write the gaps between quotes like other lengths of time

### Faster

- Keep one row of each channel when looking for sequence gaps in chunks

### Documentation

- Add the documentation site with install, quick start, configuration and check list
- Add the changelog
- Describe the architecture for contributors
- Bring the changelog up to date
- Say how empty CSV lines and dates far from today are treated
- Add a README with install steps and an example
- Put the definitions of the bar checks where the command line shows them
- Say that CSV lines of only commas at the end are ignored too
- Add a page on the command line, reports and tests
- Say more exactly what a gap and a coarse time are
- List the checks in the README and show the command line
- Say that skipped checks don't change the exit code
- Publish precision and recall for every check
- Say what a day of real data showed about two checks
- Get a newcomer to a first report, and say what versions may change
- Say where outlier_prints can differ between the engines
- Run the tests in parallel
- Add the pipeline helpers to the public API and link their guides
- Name the kinds of lookback as in the code
- Add the stream to the public API
- Add guides for pipelines, data in chunks and your own checks
- Say how to test a check of your own
- Sequence gaps keeps one row of each channel between chunks
