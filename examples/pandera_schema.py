"""Check bars with a Pandera schema, next to rules of its own.

uv run python examples/pandera_schema.py
"""

import pandera.polars as pa
import polars as pl

from tickcheck.integrations.pandera import schema_checks

schema = pa.DataFrameSchema(
    {"symbol": pa.Column(str), "volume": pa.Column(int, pa.Check.ge(0))},
    checks=schema_checks({"kind": "bars", "checks": {"ohlc_consistency": None}}),
)

bars = pl.DataFrame(
    {
        "ts": ["2026-03-09T13:30:00Z", "2026-03-09T13:31:00Z", "2026-03-09T13:32:00Z"],
        "symbol": ["ACME", "ACME", "ACME"],
        "open": [101.5, 101.6, 101.4],
        "high": [101.7, 101.6, 101.8],
        "low": [101.4, 101.3, 101.2],
        "close": [101.6, 101.9, 101.5],
        "volume": [1200, 900, 700],
    }
)


def main() -> None:
    try:
        schema.validate(bars, lazy=True)
    except pa.errors.SchemaErrors as error:
        for case in error.failure_cases.iter_rows(named=True):
            print(f"{case['check']} failed in row {case['index']}: {case['failure_case']}")


if __name__ == "__main__":
    main()
