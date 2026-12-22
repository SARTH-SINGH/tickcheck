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

### Fixed

- Ship the py.typed marker so type checkers use the annotations

### Documentation

- Add the documentation site with install, quick start, configuration and check list
- Add the changelog
- Describe the architecture for contributors
