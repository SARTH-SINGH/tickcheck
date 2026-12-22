"""The package installs, imports and declares what users rely on."""

import subprocess
import sys
from importlib import metadata, resources

import polars as pl

import tickcheck


def test_version_matches_installed_metadata() -> None:
    assert tickcheck.__version__ == metadata.version("tickcheck")


def test_ships_type_information() -> None:
    assert resources.files("tickcheck").joinpath("py.typed").is_file()


def test_imports_without_the_duckdb_extra() -> None:
    # A None entry in sys.modules makes any import of that name fail, as if it weren't installed.
    code = (
        "import sys; sys.modules['duckdb'] = None; sys.modules['pyarrow'] = None; import tickcheck"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def test_declared_engines_exchange_data_exactly() -> None:
    """Guards the lower bounds in pyproject.toml: Polars -> DuckDB -> Polars changes nothing."""
    import duckdb

    sent = pl.DataFrame(
        {
            "ts_ns": [1_772_953_199_999_999_999, None, -1],
            "price": [0.1 + 0.2, None, 1e-300],
            "symbol": ["BTC-USD", None, ""],
        }
    )
    with duckdb.connect() as con:
        con.register("sent", sent)
        received = con.sql("SELECT * FROM sent").pl()
    assert received.schema == sent.schema
    assert received.equals(sent)
