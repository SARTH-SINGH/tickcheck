"""Turns every kind of input into one table, the same on both backends.

The table has `row` (0-based position in the input), `ts_ns` (nanoseconds since 1970 UTC),
`symbol`, and then the kind's columns from `tickcheck.model.COLUMNS`. Missing optional columns,
NaN and infinity are null. Nothing after this module needs to know about input types, time units
or time zones.

DuckDB reads Parquet itself. Every other input, and any Parquet file DuckDB would read
differently, is prepared by Polars and handed over, so there is only one reading of it.
"""

import glob
import os
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, TypeAlias

import polars as pl

from tickcheck.config import Config
from tickcheck.model import COLUMNS, NS_PER_UNIT, OPTIONAL, DataError, TimeUnit

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation

AnyPath: TypeAlias = "str | os.PathLike[str]"
Data: TypeAlias = "pl.DataFrame | pl.LazyFrame | AnyPath | Sequence[AnyPath] | DuckDBPyRelation"
"""What can be checked. Files are Parquet or CSV, and a path may be a glob."""

BOOK_SIDES: Final[Mapping[str, str]] = MappingProxyType(
    {
        **dict.fromkeys(("bid", "Bid", "BID", "buy", "Buy", "BUY"), "bid"),
        **dict.fromkeys(("ask", "Ask", "ASK", "sell", "Sell", "SELL"), "ask"),
    }
)
"""How the sides of a book may be written. Anything else becomes null."""

_INT64 = range(-(2**63), 2**63)
_ISO_DATE = r"^\d{4}-\d{2}-\d{2}([T ]|$)"


@dataclass(frozen=True)
class DataInfo:
    """What a run needs to know about its data besides the rows."""

    ts_unit: TimeUnit
    """The unit the input stored its times in. Times written as text count as `ns`."""
    rows: int
    symbols: int
    first_ts_ns: int | None
    """The earliest time, which need not be in the first row."""
    last_ts_ns: int | None


@dataclass(frozen=True)
class _Input:
    """Input whose columns are all there and of a type that can be converted."""

    frame: pl.LazyFrame
    types: Mapping[str, pl.DataType]
    """The type in the input, by tickcheck's name. Missing optional columns aren't listed."""
    names: Mapping[str, str]
    """The name in the input, by tickcheck's name."""
    parquet: tuple[str, ...] = ()
    """The files behind `frame`, when they are Parquet and nothing was converted yet."""


def normalize_polars(data: Data, config: Config) -> tuple[pl.LazyFrame, DataInfo]:
    """The normalized table as a LazyFrame. Parquet files are read when it is collected."""
    source = _open(data, config)
    info = _inspect(source, config)
    return _to_polars(source, config, info), info


def normalize_duckdb(con: "DuckDBPyConnection", data: Data, config: Config, table: str) -> DataInfo:
    """Create the normalized table in `con`, under the name `table`."""
    source = _open(data, config)
    info = _inspect(source, config)
    if _duckdb_reads_the_same(con, source):
        files = ", ".join(_text(path) for path in source.parquet)
        query = (
            f"{_select(source, config, info)} FROM read_parquet([{files}], hive_partitioning=false)"
        )
        con.execute(f"CREATE TABLE {_name(table)} AS {query}")
        return info
    handover = f"{table}_input"
    con.register(handover, _to_polars(source, config, info).collect())
    try:
        con.execute(f"CREATE TABLE {_name(table)} AS SELECT * FROM {_name(handover)}")
    finally:
        con.unregister(handover)
    return info


def column_names(data: Data) -> list[str]:
    """The names of the columns, without reading the data. Of files, those of the first."""
    if isinstance(data, pl.DataFrame):
        return data.columns
    if isinstance(data, pl.LazyFrame):
        with _reading("the data"):
            return data.collect_schema().names()
    if _is_relation(data):
        return list(data.columns)  # type: ignore[union-attr]
    items = [data] if isinstance(data, str | os.PathLike) else data
    if not isinstance(items, Sequence):
        raise DataError(f"can't read data of type {type(data).__name__}")
    paths = [path for item in items for path in _expand(item)]
    if not paths:
        raise DataError("no files to read")
    with _reading(paths[0]):
        if _format(paths[0]) == "parquet":
            return list(pl.read_parquet_schema(paths[0]))
        return pl.read_csv(paths[0], infer_schema=False, n_rows=0).columns


# ---------------------------------------------------------------- opening the input


def _open(data: Data, config: Config) -> _Input:
    if isinstance(data, pl.DataFrame):
        return _from_frame(data, config)
    if isinstance(data, pl.LazyFrame):
        # Collected once: a plan may give its rows in another order each time it runs.
        with _reading("the data"):
            names = _find(data.collect_schema(), config, "the data")
            frame = data.select(_distinct(names)).collect()
        return _from_frame(frame, config)
    if _is_relation(data):
        with _reading("the data"):
            frame = data.pl()  # type: ignore[union-attr]
        return _from_frame(frame, config)
    if isinstance(data, str | os.PathLike):
        return _from_files(_expand(data), config)
    if isinstance(data, Sequence):
        return _from_files([path for item in data for path in _expand(item)], config)
    raise DataError(f"can't read data of type {type(data).__name__}")


def _is_relation(data: object) -> bool:
    # Only a program that already imported DuckDB can have one of its relations.
    duckdb = sys.modules.get("duckdb")
    return duckdb is not None and isinstance(data, duckdb.DuckDBPyRelation)


def _from_frame(frame: pl.DataFrame, config: Config, where: str = "the data") -> _Input:
    names = _find(frame.schema, config, where)
    if frame.schema[names["ts"]] == pl.String:
        frame = frame.with_columns(_parse_times(frame[names["ts"]], config, where))
    return _Input(frame.lazy(), _check_types(frame.schema, names, config, where), names)


def _from_files(paths: list[str], config: Config) -> _Input:
    if not paths:
        raise DataError("no files to read")
    formats = {_format(path) for path in paths}
    if len(formats) > 1:
        raise DataError("the files must all be of one type, Parquet or CSV")
    return _from_csv(paths, config) if formats == {"csv"} else _from_parquet(paths, config)


def _expand(item: AnyPath) -> list[str]:
    path = os.fspath(item)
    if os.path.isdir(path):
        raise DataError(f"{path}: is a folder. Use a pattern such as {path}/*.parquet")
    if os.path.exists(path):  # Before looking for patterns, as a file name may contain [ or *.
        return [path]
    found = sorted(glob.glob(path, recursive=True))
    if not found:
        raise DataError(f"{path}: no such file")
    return found


def _format(path: str) -> str:
    name = path.lower()
    if name.endswith((".parquet", ".pq")):
        return "parquet"
    if name.endswith((".csv", ".csv.gz", ".csv.zst")):
        return "csv"
    raise DataError(f"{path}: a data file ends in .parquet, .pq, .csv, .csv.gz or .csv.zst")


def _from_parquet(paths: list[str], config: Config) -> _Input:
    first: dict[str, pl.DataType] | None = None
    names: dict[str, str] = {}
    for path in paths:
        with _reading(path):
            schema = pl.Schema(pl.read_parquet_schema(path))
        names = _find(schema, config, path)
        types = {name: schema[column] for name, column in names.items()}
        first = types if first is None else first
        for name in {**first, **types}:
            here, there = types.get(name), first.get(name)
            if here != there:
                left, right = here or "missing", there or "missing"
                raise DataError(f"{path}: {name!r} is {left}, but {right} in {paths[0]}")
    # The columns that matter were just compared, so differences in others are fine.
    frame = pl.scan_parquet(
        paths,
        glob=False,
        hive_partitioning=False,
        extra_columns="ignore",
        missing_columns="insert",
    ).select(_distinct(names))
    where = paths[0]
    with _reading(where):
        schema = frame.collect_schema()
        if schema[names["ts"]] == pl.String:
            return _from_frame(frame.collect(), config, where)
    return _Input(frame, _check_types(schema, names, config, where), names, tuple(paths))


def _from_csv(paths: list[str], config: Config) -> _Input:
    """Read every cell as text and convert it here, so that no engine guesses a type."""
    parts = []
    for path in paths:
        with _reading(path):
            raw = _without_empty_end(pl.read_csv(path, infer_schema=False))
        names = _find(raw.schema, config, path)
        columns = {name: raw[column].str.strip_chars() for name, column in names.items()}
        for name, dtype in COLUMNS[config.kind].items():
            if name in columns and dtype != pl.String:
                columns[name] = _cast_text(columns[name], dtype, name, path)
        columns["ts"] = _parse_times(columns["ts"], config, path)
        parts.append(pl.DataFrame(columns))
    for path, part in zip(paths, parts, strict=True):
        if set(part.columns) != set(parts[0].columns):
            raise DataError(f"{path}: has other columns than {paths[0]}")
    frame = pl.concat([part.select(parts[0].columns) for part in parts])
    names = {name: name for name in frame.columns}
    return _Input(frame.lazy(), _check_types(frame.schema, names, config, paths[0]), names)


def _without_empty_end(cells: pl.DataFrame) -> pl.DataFrame:
    """Leave out lines without any value at the end, also those of only commas.

    Others stay, so that row numbers match the file.
    """
    filled = cells.select(pl.any_horizontal(pl.all().is_not_null()).arg_true().max()).item()
    return cells.head(0 if filled is None else filled + 1)


@contextmanager
def _reading(path: str) -> Iterator[None]:
    failures: tuple[type[Exception], ...] = (pl.exceptions.PolarsError, OSError)
    duckdb = sys.modules.get("duckdb")
    if duckdb is not None:
        failures = (*failures, duckdb.Error)
    try:
        yield
    except failures as error:
        raise DataError(f"{path}: can't be read: {error}") from error


# ---------------------------------------------------------------- columns and types


def _find(schema: Mapping[str, object], config: Config, where: str) -> dict[str, str]:
    """The input's name for each column it has, by tickcheck's name."""
    names, missing = {}, []
    for name in ("ts", "symbol", *COLUMNS[config.kind]):
        column = config.columns.get(name, name)
        if column in schema:
            names[name] = column
        elif name in config.columns or name not in OPTIONAL[config.kind]:
            missing.append(repr(column))
    if missing:
        raise DataError(f"{where}: missing {', '.join(missing)}. It has {', '.join(schema)}")
    return names


def _distinct(names: Mapping[str, str]) -> list[str]:
    return list(dict.fromkeys(names.values()))


def _check_types(
    schema: Mapping[str, pl.DataType], names: Mapping[str, str], config: Config, where: str
) -> dict[str, pl.DataType]:
    types = {name: schema[column] for name, column in names.items()}
    for name, dtype in types.items():
        if name == "ts":
            fits, wanted = dtype.is_integer() or dtype in (pl.Datetime, pl.Date), "a time"
        elif name == "symbol" or COLUMNS[config.kind][name] == pl.String:
            fits = dtype.is_integer() or dtype in (pl.String, pl.Categorical, pl.Enum)
            wanted = "text"
        elif COLUMNS[config.kind][name] == pl.Int64:
            fits, wanted = dtype.is_integer(), "whole numbers"
        else:
            fits, wanted = dtype.is_numeric(), "numbers"
        if not fits and dtype != pl.Null:
            raise DataError(f"{where}: {names[name]!r} is {dtype}, but should be {wanted}")
    if types["ts"].is_integer() and config.ts_unit is None:
        raise DataError(
            f"{where}: {names['ts']!r} has whole numbers. Set ts_unit to d, s, ms, us or ns"
        )
    return types


def _cast_text(cells: pl.Series, dtype: pl.DataType, name: str, where: str) -> pl.Series:
    values = cells.cast(dtype, strict=False)
    _all_converted(cells, values, name, where, f"is not {dtype}")
    return values


def _parse_times(cells: pl.Series, config: Config, where: str) -> pl.Series:
    if config.ts_unit is not None:
        return _cast_text(cells, pl.Int64(), "ts", where).alias(cells.name)
    with _reading(where):
        times = parse_iso(cells)
    hint = "is not an ISO 8601 time, or out of range. For whole numbers, set ts_unit"
    _all_converted(cells, times, "ts", where, hint)
    return times


def parse_iso(cells: pl.Series) -> pl.Series:
    """ISO 8601 text as UTC times in nanoseconds. What can't be read becomes null."""
    # Nothing but ISO: 08/03/2026 is two different days, depending on who wrote it.
    iso = cells.set(~cells.str.contains(_ISO_DATE), None)
    if iso.null_count() == len(iso):
        return iso.cast(pl.Datetime("ns", "UTC"))
    # Asking for nanoseconds turns the year 9999 into another year without an error.
    coarse = iso.str.to_datetime(time_unit="us", time_zone="UTC", strict=False).to_physical()
    fits = coarse.is_between(_INT64[0] // 1000 + 1, _INT64[-1] // 1000 - 1)
    iso = iso.set(~fits, None)
    if iso.null_count() == len(iso):
        return iso.cast(pl.Datetime("ns", "UTC"))
    return iso.str.to_datetime(time_unit="ns", time_zone="UTC", strict=False)


def _all_converted(
    before: pl.Series, after: pl.Series, name: str, where: str, problem: str
) -> None:
    lost = before.filter(before.is_not_null() & after.is_null())
    if len(lost):
        raise DataError(f"{where}: {name!r} has {lost[0]!r}, which {problem}")


# ---------------------------------------------------------------- the normalized table


def _inspect(source: _Input, config: Config) -> DataInfo:
    """Read the times and symbols once, and refuse numbers that 64 bits can't hold.

    Both engines have ways to turn those into null or another number without an error.
    """
    ts, symbol = pl.col(source.names["ts"]), pl.col(source.names["symbol"])
    wanted = {
        "rows": pl.len(),
        "symbols": symbol.drop_nulls().n_unique(),
        "ts_min": ts.to_physical().min(),
        "ts_max": ts.to_physical().max(),
    }
    if "seq" in source.names:
        wanted["seq_min"] = pl.col(source.names["seq"]).min()
        wanted["seq_max"] = pl.col(source.names["seq"]).max()
    with _reading(source.parquet[0] if source.parquet else "the data"):
        found = source.frame.select(**wanted).collect().row(0, named=True)
    unit = _unit(source.types["ts"], config)
    ends = [
        None if found[k] is None else found[k] * NS_PER_UNIT[unit] for k in ("ts_min", "ts_max")
    ]
    for name, value in (
        *(("ts", end) for end in ends),
        ("seq", found.get("seq_min")),
        ("seq", found.get("seq_max")),
    ):
        if value is not None and value not in _INT64:
            hint = f" of nanoseconds. Is {unit} its unit?" if name == "ts" else ""
            raise DataError(
                f"{source.names[name]!r} has {value}, which does not fit in 64 bits{hint}"
            )
    return DataInfo(unit, found["rows"], found["symbols"], ends[0], ends[1])


def _unit(dtype: pl.DataType, config: Config) -> TimeUnit:
    if isinstance(dtype, pl.Datetime):
        return dtype.time_unit
    if dtype == pl.Date:
        return "d"
    return config.ts_unit or "ns"


def _to_polars(source: _Input, config: Config, info: DataInfo) -> pl.LazyFrame:
    ts = pl.col(source.names["ts"]).to_physical().cast(pl.Int64)
    columns = {
        "ts_ns": ts * NS_PER_UNIT[info.ts_unit],
        "symbol": pl.col(source.names["symbol"]).cast(pl.String),
    }
    for name, dtype in COLUMNS[config.kind].items():
        if name not in source.names:
            columns[name] = pl.lit(None, dtype)
            continue
        value = pl.col(source.names[name]).cast(dtype)
        if dtype == pl.Float64:
            value = pl.when(value.is_finite()).then(value)
        elif name == "side" and config.kind == "book_l2":
            value = value.replace_strict(dict(BOOK_SIDES), default=None, return_dtype=pl.String)
        columns[name] = value
    indexed = source.frame.with_row_index("\0row")
    return indexed.select(pl.col("\0row").cast(pl.Int64).alias("row"), **columns)


def _select(source: _Input, config: Config, info: DataInfo) -> str:
    """The SQL twin of `_to_polars`."""
    ts = _name(source.names["ts"])
    if isinstance(source.types["ts"], pl.Datetime):
        ts = f"epoch_ns({ts})"
    else:
        ts = f"CAST({ts} AS BIGINT) * {NS_PER_UNIT[info.ts_unit]}"
    columns = {
        "row": "CAST(row_number() OVER () - 1 AS BIGINT)",
        "ts_ns": ts,
        "symbol": f"CAST({_name(source.names['symbol'])} AS VARCHAR)",
    }
    sql_types = {pl.Float64(): "DOUBLE", pl.Int64(): "BIGINT", pl.String(): "VARCHAR"}
    for name, dtype in COLUMNS[config.kind].items():
        if name not in source.names:
            columns[name] = f"CAST(NULL AS {sql_types[dtype]})"
            continue
        value = f"CAST({_name(source.names[name])} AS {sql_types[dtype]})"
        if dtype == pl.Float64:
            value = f"CASE WHEN isfinite({value}) THEN {value} END"
        elif name == "side" and config.kind == "book_l2":
            cases = " ".join(f"WHEN {_text(k)} THEN {_text(v)}" for k, v in BOOK_SIDES.items())
            value = f"CASE {value} {cases} END"
        columns[name] = value
    return "SELECT " + ", ".join(f"{sql} AS {_name(name)}" for name, sql in columns.items())


def _duckdb_reads_the_same(con: "DuckDBPyConnection", source: _Input) -> bool:
    """Whether DuckDB can read the files itself and get what Polars gets."""
    if not source.parquet or any(glob.has_magic(path) for path in source.parquet):
        return False
    # DuckDB ignores case in names, so it could take `Price` when asked for `price`.
    for path in source.parquet:
        folded = [name.casefold() for name in pl.read_parquet_schema(path)]
        if len(folded) != len(set(folded)):
            return False
    plain = (pl.Datetime, pl.Decimal, pl.Float32, pl.Float64, pl.String)
    small = (pl.Int8, pl.Int16, pl.Int32, pl.Int64, pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64)
    if any(dtype not in (*plain, *small) for dtype in source.types.values()):
        return False
    ts = source.types["ts"]
    if not isinstance(ts, pl.Datetime):
        return True
    # Some old files hold nanoseconds that DuckDB reads as microseconds.
    column = _name(source.names["ts"])
    for path in source.parquet:
        query = f"DESCRIBE SELECT {column} FROM read_parquet({_text(path)})"
        if ("_NS" in con.execute(query).fetchall()[0][1]) != (ts.time_unit == "ns"):
            return False
    return True


def _name(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"
