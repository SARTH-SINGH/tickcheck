"""`assert_tickcheck` in a real run of pytest."""

import polars as pl
import pytest

from tickcheck.model import ConfigError
from tickcheck.pytest_plugin import assert_tickcheck

pytest_plugins = ["pytester"]

DATA = """
import polars as pl

CONFIG = {"kind": "trades", "checks": {"nonpositive_values": None}}
PRICES = [1.0] * 10 + [0.0] * 8
DATA = pl.DataFrame({
    "ts": ["2026-03-09T13:30:00Z"] * 18, "symbol": ["A"] * 18, "price": PRICES, "size": [1.0] * 18
})
"""


def test_the_message_shows_the_check_the_count_and_the_first_bad_rows(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyfile(
        DATA
        + """
from tickcheck.pytest_plugin import assert_tickcheck

def test_imported():
    assert_tickcheck(DATA, CONFIG)

def test_fixture_on_duckdb(assert_tickcheck):
    assert_tickcheck(DATA, CONFIG, backend="duckdb")

def test_fine(assert_tickcheck):
    assert assert_tickcheck(DATA.head(10), CONFIG).summary.passed == 1
"""
    )
    result = pytester.runpytest_subprocess()
    result.assert_outcomes(passed=1, failed=2)
    lines = [
        "*AssertionError: tickcheck found problems",
        "*FAIL * nonpositive_values * 8 violations in 18 rows",
        "*row 10, A, 2026-03-09T13:30:00.000000000Z: price is 0.0",
        "*row 14, A, *",
        "*and 3 more",
        "*NOT OK: 1 failed",
    ]
    result.stdout.fnmatch_lines([*lines, *lines])
    assert "row 15" not in result.stdout.str()
    # The traceback ends at the line in the test and leaves out this library.
    result.stdout.fnmatch_lines(["test_the_message*.py:*: AssertionError"])
    assert "pytest_plugin.py" not in result.stdout.str()


def test_warnings_pass_and_mistakes_are_errors() -> None:
    data = pl.DataFrame({"ts": ["2026-03-09"], "symbol": ["A"], "price": [0.0], "size": [1]})
    config = {"kind": "trades", "checks": {"nonpositive_values": {"severity": "warn"}}}
    assert assert_tickcheck(data, config).summary.failed == 1
    with pytest.raises(ConfigError, match="no checks"):
        assert_tickcheck(data, {"kind": "trades"})
