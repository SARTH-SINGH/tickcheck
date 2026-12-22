"""Both backends turn the same input into the same table."""

import math
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import polars as pl
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from tickcheck.config import Config
from tickcheck.model import COLUMNS, KINDS, DataError, Kind
from tickcheck.normalize import Data, DataInfo, normalize_duckdb, normalize_polars

NS = 1_772_980_200_123_456_789
PER_UNIT = {"s": 10**9, "ms": 10**6, "us": 10**3, "ns": 1}
INF = math.inf
NAN = math.nan


@pytest.fixture
def con() -> Iterator[duckdb.DuckDBPyConnection]:
    with duckdb.connect() as connection:
        yield connection


def trades(**columns: Any) -> pl.DataFrame:
    base: dict[str, Any] = {"ts": [NS], "symbol": ["A"], "price": [1.5], "size": [2.0]}
    return pl.DataFrame({**base, **columns})


def in_polars(data: Data, config: Config) -> tuple[pl.DataFrame, DataInfo]:
    frame, info = normalize_polars(data, config)
    return frame.collect().sort("row"), info


def in_duckdb(
    con: duckdb.DuckDBPyConnection, data: Data, config: Config
) -> tuple[pl.DataFrame, DataInfo]:
    con.execute("DROP TABLE IF EXISTS normalized")
    info = normalize_duckdb(con, data, config, "normalized")
    return con.sql("SELECT * FROM normalized ORDER BY row").pl(), info


def in_both(con: duckdb.DuckDBPyConnection, data: Data, config: Config) -> pl.DataFrame:
    """The normalized table, after checking that both backends agree on all of it."""
    left, left_info = in_polars(data, config)
    right, right_info = in_duckdb(con, data, config)
    assert (
        left.schema
        == right.schema
        == {"row": pl.Int64, "ts_ns": pl.Int64}
        | {
            "symbol": pl.String,
            **COLUMNS[config.kind],
        }
    )
    assert left.equals(right)
    assert left_info == right_info
    assert left_info.rows == left.height
    return left


# ---------------------------------------------------------------- time


@pytest.mark.parametrize("zone", [None, "UTC", "America/New_York"])
@pytest.mark.parametrize("unit", ["ms", "us", "ns"])
def test_parquet_times_in_every_unit_and_zone(
    con: duckdb.DuckDBPyConnection, tmp_path: Path, unit: str, zone: str | None
) -> None:
    ticks = [NS // PER_UNIT[unit], None, -1, NS // PER_UNIT[unit]]
    ts = pl.Series("ts", ticks, pl.Int64).cast(pl.Datetime(unit))  # type: ignore[arg-type]
    if zone:
        ts = ts.dt.replace_time_zone("UTC").dt.convert_time_zone(zone)
    path = tmp_path / "t.parquet"
    pl.DataFrame(
        {
            "ts": ts,
            "symbol": ["A", "B", None, "A"],
            "price": [1.0, NAN, None, INF],
            "size": [0.1, -INF, 0.0, 3.0],
            "seq": [1, None, 3, 2**53 + 1],
        }
    ).write_parquet(path)
    got = in_both(con, path, Config(kind="trades"))
    k = PER_UNIT[unit]
    assert got["ts_ns"].to_list() == [NS // k * k, None, -k, NS // k * k]
    assert got["row"].to_list() == [0, 1, 2, 3]
    assert got["price"].to_list() == [1.0, None, None, None]
    assert got["size"].to_list() == [0.1, None, 0.0, 3.0]
    assert got["seq"].to_list() == [1, None, 3, 2**53 + 1]
    assert got["side"].to_list() == [None] * 4
    _, info = in_polars(path, Config(kind="trades"))
    assert info == DataInfo(
        ts_unit=unit,  # type: ignore[arg-type]
        rows=4,
        symbols=2,
        first_ts_ns=-k,
        last_ts_ns=NS // k * k,
    )


@pytest.mark.parametrize("unit", ["s", "ms", "us", "ns"])
@pytest.mark.parametrize("as_file", [True, False])
def test_whole_number_times_use_ts_unit(
    con: duckdb.DuckDBPyConnection, tmp_path: Path, unit: str, as_file: bool
) -> None:
    data: Data = trades(ts=[NS // PER_UNIT[unit]])
    if as_file:
        assert isinstance(data, pl.DataFrame)
        data.write_parquet(tmp_path / "t.parquet")
        data = tmp_path / "t.parquet"
    config = Config.model_validate({"kind": "trades", "ts_unit": unit})
    got = in_both(con, data, config)
    assert got["ts_ns"].to_list() == [NS // PER_UNIT[unit] * PER_UNIT[unit]]


def test_whole_number_times_without_a_unit_are_refused(con: duckdb.DuckDBPyConnection) -> None:
    with pytest.raises(DataError, match="ts_unit"):
        in_polars(trades(), Config(kind="trades"))
    with pytest.raises(DataError, match="ts_unit"):
        in_duckdb(con, trades(), Config(kind="trades"))


@pytest.mark.parametrize("value", [2**62, -(2**62)])
@pytest.mark.parametrize("typed", [True, False])
@pytest.mark.parametrize("as_file", [True, False])
def test_times_that_do_not_fit_are_refused_not_wrapped(
    con: duckdb.DuckDBPyConnection, tmp_path: Path, value: int, typed: bool, as_file: bool
) -> None:
    ts = pl.Series("ts", [value], pl.Int64)
    frame = trades(ts=ts.cast(pl.Datetime("us")) if typed else ts)
    data: Data = frame
    if as_file:
        frame.write_parquet(tmp_path / "t.parquet")
        data = tmp_path / "t.parquet"
    config = Config(kind="trades", ts_unit="us")
    with pytest.raises(DataError, match="does not fit"):
        in_polars(data, config)
    with pytest.raises(DataError, match="does not fit"):
        in_duckdb(con, data, config)


def test_the_limits_of_the_time_range_are_accepted(con: duckdb.DuckDBPyConnection) -> None:
    ends = [-(2**63), 2**63 - 1]
    frame = pl.DataFrame({"ts": ends, "symbol": ["A", "A"], "price": [1.0, 1.0], "size": [1, 1]})
    got = in_both(con, frame, Config(kind="trades", ts_unit="ns"))
    assert got["ts_ns"].to_list() == ends


def test_dates_are_midnight_utc(con: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    path = tmp_path / "b.parquet"
    prices = {name: [1.0] for name in ("open", "high", "low", "close", "volume")}
    pl.DataFrame({"ts": [date(2026, 3, 8)], "symbol": ["A"], **prices}).write_parquet(path)
    got = in_both(con, path, Config(kind="bars"))
    assert got["ts_ns"].to_list() == [1_772_928_000 * 10**9]
    assert in_polars(path, Config(kind="bars"))[1].ts_unit == "d"


# ---------------------------------------------------------------- inputs


def test_every_input_type_gives_the_same_table(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    frame = trades(ts=pl.Series([NS]).cast(pl.Datetime("ns", "UTC")), seq=[7])
    frame.write_parquet(tmp_path / "t.parquet")
    frame.write_csv(tmp_path / "t.csv")
    config = Config(kind="trades")
    with duckdb.connect() as other:
        other.register("frame", frame)
        relation = other.sql("SELECT * FROM frame")
        inputs: list[Data] = [
            frame,
            frame.lazy(),
            tmp_path / "t.parquet",
            str(tmp_path / "*.parquet"),
            [tmp_path / "t.parquet"],
            tmp_path / "t.csv",
            relation,
        ]
        tables = [in_both(con, data, config) for data in inputs]
    for table in tables[1:]:
        assert table.equals(tables[0])


@pytest.mark.parametrize("suffix", ["parquet", "csv"])
def test_a_glob_reads_files_in_name_order(
    con: duckdb.DuckDBPyConnection, tmp_path: Path, suffix: str
) -> None:
    for name, first in (("b", 2), ("a", 0), ("c", 4)):
        frame = trades(
            ts=[NS, NS],
            symbol=["A", "A"],
            price=[1.0, 1.0],
            size=[1.0, 1.0],
            seq=[first, first + 1],
        )
        if suffix == "csv":
            frame.write_csv(tmp_path / f"{name}.csv")
        else:
            frame.write_parquet(tmp_path / f"{name}.parquet")
    got = in_both(con, str(tmp_path / f"*.{suffix}"), Config(kind="trades", ts_unit="ns"))
    assert got["seq"].to_list() == [0, 1, 2, 3, 4, 5]


def test_input_order_survives_many_row_groups(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    n = 300_000
    frame = pl.DataFrame({"seq": pl.arange(0, n, eager=True)}).with_columns(
        ts=pl.col("seq"), symbol=pl.lit("A"), price=1.0, size=1.0
    )
    frame.write_parquet(tmp_path / "t.parquet", row_group_size=7_000)
    got = in_both(con, tmp_path / "t.parquet", Config(kind="trades", ts_unit="ns"))
    assert (got["row"] == got["seq"]).all()


@pytest.mark.parametrize("name", ["it's [1].parquet", "day=8 {a}.parquet", "ünï?.parquet"])
def test_odd_file_names(con: duckdb.DuckDBPyConnection, tmp_path: Path, name: str) -> None:
    trades(price=[9.0]).write_parquet(tmp_path / name)
    trades(price=[1.0]).write_parquet(tmp_path / "it's 1.parquet")
    got = in_both(con, tmp_path / name, Config(kind="trades", ts_unit="ns"))
    assert got["price"].to_list() == [9.0]


def test_column_mapping_and_names_differing_only_in_case(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    frame = trades().rename({"ts": "T"}).with_columns(pl.lit(7.0).alias("PRICE"), t=pl.lit(5))
    path = tmp_path / "t.parquet"
    frame.write_parquet(path)
    config = Config(kind="trades", ts_unit="ns", columns={"ts": "T", "price": "PRICE"})
    got = in_both(con, path, config)
    assert got["price"].to_list() == [7.0]
    assert got["ts_ns"].to_list() == [NS]


def test_a_quote_in_a_column_name(con: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    trades().rename({"price": 'p"x'}).write_parquet(tmp_path / "t.parquet")
    config = Config(kind="trades", ts_unit="ns", columns={"price": 'p"x'})
    assert in_both(con, tmp_path / "t.parquet", config)["price"].to_list() == [1.5]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("as_file", [True, False])
def test_empty_tables(
    con: duckdb.DuckDBPyConnection, tmp_path: Path, kind: Kind, as_file: bool
) -> None:
    schema: dict[str, Any] = {"ts": pl.Datetime("us"), "symbol": pl.String, **COLUMNS[kind]}
    data: Data = pl.DataFrame(schema=schema)
    if as_file:
        pl.DataFrame(schema=schema).write_parquet(tmp_path / "t.parquet")
        data = tmp_path / "t.parquet"
    assert in_both(con, data, Config(kind=kind)).is_empty()
    info = in_polars(data, Config(kind=kind))[1]
    assert (info.rows, info.symbols, info.first_ts_ns, info.last_ts_ns) == (0, 0, None, None)


def test_the_input_is_never_changed(con: duckdb.DuckDBPyConnection) -> None:
    frame = trades(price=[NAN])
    before = frame.clone()
    in_both(con, frame, Config(kind="trades", ts_unit="ns"))
    assert frame.equals(before)
    assert frame.columns == before.columns


# ---------------------------------------------------------------- values


def test_book_sides_become_bid_and_ask(con: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    sides = ["bid", "ASK", "Buy", "sell", "both", "", None]
    n = len(sides)
    frame = pl.DataFrame(
        {"ts": [NS] * n, "symbol": ["A"] * n, "side": sides, "price": [1.0] * n, "size": [1.0] * n}
    )
    frame.write_parquet(tmp_path / "t.parquet")
    got = in_both(con, tmp_path / "t.parquet", Config(kind="book_l2", ts_unit="ns"))
    assert got["side"].to_list() == ["bid", "ask", "bid", "ask", None, None, None]


def test_trade_sides_are_left_alone(con: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    trades(side=["Buy"]).write_parquet(tmp_path / "t.parquet")
    got = in_both(con, tmp_path / "t.parquet", Config(kind="trades", ts_unit="ns"))
    assert got["side"].to_list() == ["Buy"]


NUMBER_TYPES = [
    (pl.Float32, st.floats(width=32)),
    (pl.Float64, st.floats()),
    (pl.Int64, st.integers(-(2**63), 2**63 - 1)),
    (pl.UInt64, st.integers(0, 2**64 - 1)),
    (pl.Decimal(38, 18), st.decimals(-(10**19), 10**19, places=18)),
    (pl.Decimal(12, 4), st.decimals(-(10**7), 10**7, places=4)),
]


@pytest.mark.parametrize(("dtype", "values"), NUMBER_TYPES, ids=[str(t) for t, _ in NUMBER_TYPES])
@settings(
    max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(data=st.data())
def test_every_number_type_converts_the_same(
    tmp_path: Path, dtype: Any, values: Any, data: st.DataObject
) -> None:
    prices = data.draw(st.lists(st.none() | values, min_size=1, max_size=40))
    n = len(prices)
    frame = pl.DataFrame(
        {
            "ts": [0] * n,
            "symbol": ["A"] * n,
            "price": pl.Series(prices, dtype=dtype),
            "size": [1.0] * n,
        }
    )
    path = tmp_path / "n.parquet"
    frame.write_parquet(path)
    with duckdb.connect() as con:
        got = in_both(con, path, Config(kind="trades", ts_unit="ns"))["price"].to_list()
    for before, after in zip(frame["price"].to_list(), got, strict=True):
        if before is None or (not isinstance(before, Decimal) and not math.isfinite(before)):
            assert after is None
        else:
            assert after == float(before)


def test_text_columns_take_categories_and_whole_numbers(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    frame = trades(symbol=pl.Series(["A"], dtype=pl.Categorical), trade_id=[2**63 - 1])
    frame.write_parquet(tmp_path / "t.parquet")
    for data in (frame, tmp_path / "t.parquet"):
        got = in_both(con, data, Config(kind="trades", ts_unit="ns"))
        assert got["symbol"].to_list() == ["A"]
        assert got["trade_id"].to_list() == [str(2**63 - 1)]


# ---------------------------------------------------------------- CSV


def write_csv(folder: Path, ts: str, price: str = "1.5") -> Path:
    path = folder / "t.csv"
    path.write_text(f"ts,symbol,price,size,seq\n{ts},007,{price},1,5\n", encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-03-08T14:30:00.123456789Z", NS),
        ("2026-03-08 14:30:00.123456789", NS),
        ("2026-03-08T15:30:00.123456789+01:00", NS),
        ("2026-03-08", 1_772_928_000 * 10**9),
    ],
)
def test_csv_iso_times(
    con: duckdb.DuckDBPyConnection, tmp_path: Path, text: str, expected: int
) -> None:
    got = in_both(con, write_csv(tmp_path, text), Config(kind="trades"))
    assert got["ts_ns"].to_list() == [expected]
    assert got["symbol"].to_list() == ["007"]


def test_csv_whole_number_times(con: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    path = write_csv(tmp_path, str(NS // 1000), price="NaN")
    got = in_both(con, path, Config(kind="trades", ts_unit="us"))
    assert got["ts_ns"].to_list() == [NS // 1000 * 1000]
    assert got["price"].to_list() == [None]


@pytest.mark.parametrize(
    ("ts", "price", "unit", "named"),
    [
        ("08/03/2026", "1", None, "'ts'"),  # Day first or month first? Never guess.
        (str(NS), "1", None, "ts_unit"),
        ("2026-03-08", "1", "ms", "'ts'"),
        ("2026-03-08", "abc", None, "'price'"),
        ("2026-02-30", "1", None, "'ts'"),
        ("9999-12-31", "1", None, "out of range"),
        ("1600-01-01T00:00:00Z", "1", None, "out of range"),
    ],
)
def test_csv_cells_that_cannot_be_read(
    tmp_path: Path, ts: str, price: str, unit: str | None, named: str
) -> None:
    config = Config.model_validate({"kind": "trades", "ts_unit": unit})
    with pytest.raises(DataError) as caught:
        in_polars(write_csv(tmp_path, ts, price), config)
    assert named in str(caught.value)


@pytest.mark.parametrize("ending", ["", "\n", "\n\n", "\n\n\n", "\r\n\r\n"])
def test_empty_lines_at_the_end_of_a_csv_are_not_rows(
    con: duckdb.DuckDBPyConnection, tmp_path: Path, ending: str
) -> None:
    text = "ts,symbol,price,size\n1,A,1.5,1\n\n2,A,1.5,1"
    (tmp_path / "a.csv").write_bytes((text + ending).encode())
    (tmp_path / "b.csv").write_bytes((text + ending).encode())
    got = in_both(con, str(tmp_path / "*.csv"), Config(kind="trades", ts_unit="ns"))
    # An empty line in the middle stays a row, so that row numbers still match the file.
    assert got["ts_ns"].to_list() == [1, None, 2, 1, None, 2]


def test_lines_of_only_commas_at_the_end_count_as_empty(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    """Spreadsheets write them below the data. They hold nothing that a check could judge."""
    text = "ts,symbol,price,size\n1,A,1.5,1\n,,,\n2,A,1.5,1\n,,,\n\n,,,\n"
    (tmp_path / "a.csv").write_text(text)
    got = in_both(con, tmp_path / "a.csv", Config(kind="trades", ts_unit="ns"))
    assert got["ts_ns"].to_list() == [1, None, 2]


def test_a_csv_of_only_empty_lines_has_no_rows(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    (tmp_path / "a.csv").write_text("ts,symbol,price,size\n\n\n")
    assert in_both(con, tmp_path / "a.csv", Config(kind="trades", ts_unit="ns")).is_empty()


def test_text_times_in_a_column_may_have_other_offsets_and_decimals(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    times = ["2026-03-08T14:30:00Z", "2026-03-08T09:30:00.5-05:00"]
    frame = pl.DataFrame({"ts": times, "symbol": "A", "price": 1.0, "size": 1.0})
    frame.write_parquet(tmp_path / "t.parquet")
    for data in (frame, tmp_path / "t.parquet"):
        got = in_both(con, data, Config(kind="trades"))
        assert got["ts_ns"].to_list() == [1_772_980_200 * 10**9, 1_772_980_200_500_000_000]


# ---------------------------------------------------------------- unusual files


def test_nanoseconds_in_the_old_96_bit_format(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    """DuckDB reads these as microseconds."""
    pq = pytest.importorskip("pyarrow.parquet")
    frame = trades(ts=pl.Series([NS]).cast(pl.Datetime("ns")))
    pq.write_table(frame.to_arrow(), tmp_path / "t.parquet", use_deprecated_int96_timestamps=True)
    got = in_both(con, tmp_path / "t.parquet", Config(kind="trades"))
    assert got["ts_ns"].to_list() == [NS]


def test_other_columns_and_folder_names_do_not_matter(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    folder = tmp_path / "symbol=Z"
    folder.mkdir()
    trades(row=[9], extra=[1], more=[1]).write_parquet(folder / "a.parquet")
    trades(extra=["x"], another=[2]).select(pl.all().reverse()).write_parquet(folder / "b.parquet")
    got = in_both(con, str(folder / "*.parquet"), Config(kind="trades", ts_unit="ns"))
    assert got["row"].to_list() == [0, 1]
    assert got["symbol"].to_list() == ["A", "A"]


# ---------------------------------------------------------------- refusals


def refused(con: duckdb.DuckDBPyConnection, data: Data, expected: str) -> None:
    for run in (in_polars, lambda d, c: in_duckdb(con, d, c)):
        with pytest.raises(DataError) as caught:
            run(data, Config(kind="trades", ts_unit="ns"))
        assert expected in str(caught.value)


@pytest.mark.parametrize(
    ("columns", "expected"),
    [
        ({"price": ["1.5"]}, "'price'"),
        ({"seq": [1.5]}, "'seq'"),
        ({"ts": [1.5]}, "'ts'"),
        ({"symbol": [1.5]}, "'symbol'"),
        ({"seq": pl.Series([2**63], dtype=pl.UInt64)}, "'seq'"),
        ({"price": [[1.5]]}, "'price'"),
    ],
)
@pytest.mark.parametrize("as_file", [True, False])
def test_columns_of_the_wrong_type(
    con: duckdb.DuckDBPyConnection,
    tmp_path: Path,
    columns: dict[str, Any],
    expected: str,
    as_file: bool,
) -> None:
    frame = trades(**columns)
    frame.write_parquet(tmp_path / "t.parquet")
    refused(con, tmp_path / "t.parquet" if as_file else frame, expected)


def test_missing_columns_are_named(con: duckdb.DuckDBPyConnection) -> None:
    refused(con, trades().drop("price", "size"), "'price', 'size'")
    mapped = Config(kind="trades", ts_unit="ns", columns={"seq": "nope"})
    with pytest.raises(DataError, match="'nope'"):
        in_polars(trades(), mapped)


def test_files_that_disagree_on_a_type(con: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    """DuckDB would cast the second file to the first one's type and lose digits."""
    trades(seq=[1]).write_parquet(tmp_path / "a.parquet")
    trades(price=[1]).write_parquet(tmp_path / "b.parquet")
    refused(con, str(tmp_path / "*.parquet"), "b.parquet")


def test_paths_that_cannot_be_read(con: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    refused(con, tmp_path / "nope.parquet", "nope.parquet")
    refused(con, str(tmp_path / "*.parquet"), "*.parquet")
    refused(con, tmp_path, "folder")
    refused(con, [], "no files")
    (tmp_path / "t.txt").write_text("x")
    refused(con, tmp_path / "t.txt", "t.txt")
    (tmp_path / "bad.parquet").write_bytes(b"not parquet")
    refused(con, tmp_path / "bad.parquet", "bad.parquet")
    trades().write_parquet(tmp_path / "a.parquet")
    trades().write_csv(tmp_path / "a.csv")
    refused(con, [tmp_path / "a.parquet", tmp_path / "a.csv"], "one type")
    refused(con, 5, "int")  # type: ignore[arg-type]


def test_a_query_that_fails_is_a_data_error(con: duckdb.DuckDBPyConnection) -> None:
    broken = trades(price=["x"]).lazy().with_columns(pl.col("price").cast(pl.Float64))
    refused(con, broken, "can't be read")
    other = duckdb.connect()
    relation = other.sql("SELECT 1 AS ts")
    other.close()
    refused(con, relation, "can't be read")
