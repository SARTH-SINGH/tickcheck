"""Check an asset in Dagster, with one trade in it that is wrong.

    uv run python examples/dagster_asset_check.py

In a project of your own, only the asset and `trade_checks` are needed. Dagster then shows the
checks next to the asset.
"""

import dagster as dg
import polars as pl

from tickcheck.integrations.dagster import asset_checks


@dg.asset
def trades() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "ts": ["2026-03-09T13:30:00Z", "2026-03-09T13:30:01Z", "2026-03-09T13:30:02Z"],
            "symbol": ["ACME", "ACME", "ACME"],
            "price": [101.5, 0.0, 101.6],
            "size": [200, 100, 50],
        }
    )


trade_checks = asset_checks(
    trades,
    {"kind": "trades", "checks": {"nonpositive_values": None, "monotonic_timestamps": None}},
)


def main() -> None:
    quiet = {"loggers": {"console": {"config": {"log_level": "ERROR"}}}}
    result = dg.materialize([trades, trade_checks], run_config=quiet)
    for check in result.get_asset_check_evaluations():
        outcome = "passed" if check.passed else "failed"
        print(f"{check.check_name} {outcome}: {check.description}")


if __name__ == "__main__":
    main()
