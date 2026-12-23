"""Run with `pytest` once the plugin is installed."""

import polars as pl
import pytest

import tickcheck
from tickcheck.model import Backend

TRADES = pl.DataFrame(
    {
        "ts": ["2026-03-06T14:30:00Z", "2026-03-06T14:30:01Z", "2026-03-06T14:30:02Z"],
        "symbol": ["ACME"] * 3,
        "price": [10.0, 10.0, 10.0],
        "size": [100.0, 5e9, None],
    }
)


@pytest.mark.parametrize("backend", ["polars", "duckdb"])
def test_a_trade_that_is_too_large(backend: Backend) -> None:
    config = {"kind": "trades", "checks": {"my_custom_check": {"params": {"max_size": 1e9}}}}

    result = tickcheck.run(TRADES, config, backend=backend).results[0]

    assert [sample.row for sample in result.samples] == [1]
    assert result.rows_skipped == 1
