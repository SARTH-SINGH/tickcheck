"""Injected errors with known places, to measure how well the checks find them.

Nothing under `tickcheck.synth` may use the checks or the sessions of the library. If both sides
shared code, a mistake in it would cancel out and the scores would mean nothing.
"""

import importlib
import pkgutil
import zlib
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, ClassVar, Final, Literal, TypeAlias

import numpy as np
import polars as pl
from pydantic import BaseModel, ConfigDict

from tickcheck.model import Kind
from tickcheck.synth.clean import LEVELS, clean

MAX_LABELS: Final = 20
"""A report shows this many violations of a check. Labels beyond it could never be compared."""

PLACES: Final = 4
"""How often each injector strikes by default. Five injectors can trip the same check at every
place before it has too many labels."""

_SPACING: Final[Mapping[Kind, int]] = {"trades": 200, "quotes": 200, "book_l2": 20, "bars": 60}
"""Rows of one symbol (snapshots, for books) that belong to one place."""


class Label(BaseModel):
    """One violation that a perfect check reports. `row` is null for something absent."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    row: int | None
    symbol: str
    ts_ns: int


class Labels(BaseModel):
    """The truth about generated data."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    kind: Kind
    rows: int
    seed: int
    checks: dict[str, tuple[Label, ...]]


@dataclass(frozen=True)
class Absent:
    """A violation without a row: this symbol should have had one at this time."""

    symbol: str
    ts_ns: int


Marks: TypeAlias = Mapping[str, Iterable["int | Absent"]]
"""For each check, the `uid`s of the rows it should report."""


class Tools:
    """What an injector gets besides the data: the kind, random numbers, and ids for new rows."""

    def __init__(self, kind: Kind, rng: np.random.Generator, first_uid: int) -> None:
        self.kind = kind
        self.rng = rng
        self.next_uid = first_uid

    def new_uids(self, count: int) -> list[int]:
        """Ids for rows that the injector adds."""
        self.next_uid += count
        return list(range(self.next_uid - count, self.next_uid))


class Injector(ABC):
    """Puts one kind of error into clean data.

    List instances in `INJECTORS` in a module called `inject_*.py`. It is found by itself.

    All injectors for one kind of data share `MAX_LABELS` labels for each check. One that trips a
    check once at each place takes `PLACES` of them. When a check runs out, let the injector that
    is not mainly for it do the harm that trips it at fewer of its places.
    """

    name: ClassVar[str]
    """The check this is mainly for."""
    kinds: ClassVar[frozenset[Kind]]
    reach: ClassVar[int] = 1
    """How many rows of the symbol (snapshots, for books) it touches, starting at the place."""

    @abstractmethod
    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: Tools
    ) -> tuple[pl.DataFrame, Marks]:
        """Damage `data` at `places`, and say what every check should then report.

        `places` are `uid`s. Around each one, enough rows of the same symbol are left alone that
        errors don't influence each other. For books a place is the first row of a snapshot.

        Name every check the change trips, not only `name`. A price of 0 is nonpositive and also
        an outlier. A check that doesn't work on this kind of data must not be named.
        """


# ---------------------------------------------------------------- changing data


def rows_at(data: pl.DataFrame, uids: Sequence[int]) -> pl.DataFrame:
    """The rows with these `uid`s, in the order given."""
    wanted = pl.DataFrame({"uid": uids}, schema={"uid": pl.Int64})
    return wanted.join(data, on="uid", how="left", maintain_order="left").select(data.columns)


def run_from(data: pl.DataFrame, uid: int, count: int) -> list[int]:
    """The `uid`s of `count` rows of one symbol, starting at `uid`."""
    symbol = rows_at(data, [uid])["symbol"][0]
    same = data.filter(pl.col("symbol") == symbol)["uid"]
    start = int(same.index_of(uid) or 0)
    return same.slice(start, count).to_list()


def change(data: pl.DataFrame, uids: Sequence[int], **values: Sequence[Any]) -> pl.DataFrame:
    """Set columns of the rows with these `uid`s, one value for each."""
    where = {uid: at for at, uid in enumerate(uids)}
    at = pl.col("uid").replace_strict(where, default=None, return_dtype=pl.Int64)
    changes = [
        pl.when(at.is_not_null())
        .then(pl.lit(pl.Series(new, dtype=data.schema[name])).gather(at.fill_null(0)))
        .otherwise(pl.col(name))
        .alias(name)
        for name, new in values.items()
    ]
    return data.with_columns(changes)


def insert_after(data: pl.DataFrame, uids: Sequence[int], rows: pl.DataFrame) -> pl.DataFrame:
    """Add `rows`, each directly after the row with the `uid` at the same place in `uids`."""
    order = data.with_row_index("_at").with_columns(_new=pl.lit(0))
    at = rows_at(order.select("uid", "_at"), uids)["_at"]
    added = rows.select(data.columns).with_columns(_at=at, _new=pl.int_range(1, pl.len() + 1))
    joined = pl.concat(
        [order.select(added.columns), added.cast(order.select(added.columns).schema)]
    )
    return joined.sort("_at", "_new").select(data.columns)


def remove(data: pl.DataFrame, uids: Sequence[int]) -> pl.DataFrame:
    """Drop the rows with these `uid`s."""
    return data.filter(~pl.col("uid").is_in(pl.Series(uids, dtype=pl.Int64).implode()))


# ---------------------------------------------------------------- generating


@cache
def injectors() -> tuple[Injector, ...]:
    """Every injector, by name."""
    package = importlib.import_module("tickcheck.synth")
    found: list[Injector] = []
    for module in pkgutil.iter_modules(package.__path__):
        if module.name.startswith("inject_"):
            found += importlib.import_module(f"tickcheck.synth.{module.name}").INJECTORS
    return tuple(sorted(found, key=lambda injector: injector.name))


def generate(
    kind: Kind,
    rows: int,
    seed: int = 0,
    inject: Literal["all"] | Sequence[str] = (),
    places: int = PLACES,
) -> tuple[pl.DataFrame, Labels]:
    """Realistic data, damaged by the named injectors, and the truth about it.

    Injectors may add or drop rows, and books come in whole snapshots, so the number of rows is
    close to `rows` and not exactly it. The same arguments always give the same data.
    """
    chosen = _choose(kind, inject)
    data = clean(kind, rows, np.random.default_rng([seed, 0]))
    data = data.with_columns(uid=pl.int_range(pl.len(), dtype=pl.Int64))
    marks: dict[str, list[int | Absent]] = {}
    reserved = _reserve(data, kind, chosen, places, np.random.default_rng([seed, 1]))
    next_uid = data.height
    for injector in chosen:
        # By name, so that a new injector doesn't change what the others do with their places.
        rng = np.random.default_rng([seed, 2, zlib.crc32(injector.name.encode())])
        tools = Tools(kind, rng, next_uid)
        data, tripped = injector.inject(data, reserved[injector.name], tools)
        next_uid = tools.next_uid
        for check, found in tripped.items():
            marks.setdefault(check, []).extend(found)
    final = data.with_row_index("row").with_columns(pl.col("row").cast(pl.Int64))
    labels = Labels(
        kind=kind,
        rows=data.height,
        seed=seed,
        checks={check: _label(final, found) for check, found in sorted(marks.items())},
    )
    return data.drop("uid"), labels


def _choose(kind: Kind, inject: Literal["all"] | Sequence[str]) -> tuple[Injector, ...]:
    fitting = tuple(injector for injector in injectors() if kind in injector.kinds)
    if inject == "all":
        return fitting
    names = {injector.name for injector in fitting}
    for name in inject:
        if name not in names:
            raise ValueError(f"no injector {name!r} for {kind}. There are: {', '.join(names)}")
    return tuple(injector for injector in fitting if injector.name in inject)


def _reserve(
    data: pl.DataFrame,
    kind: Kind,
    chosen: Sequence[Injector],
    places: int,
    rng: np.random.Generator,
) -> dict[str, list[int]]:
    """Hand out places, so that no two are close to each other or to the ends of a symbol."""
    spacing = _SPACING[kind]
    starts = data
    if kind == "book_l2":
        starts = data.gather_every(2 * LEVELS)
    free = {
        str(symbol): frame["uid"]
        for (symbol,), frame in starts.group_by("symbol", maintain_order=True)
    }
    blocks = [
        (injector, 1 + -(-injector.reach // spacing)) for injector in chosen for _ in range(places)
    ]
    # The widest first, each to the symbol with the most room.
    room = {symbol: len(uids) // spacing - 1 for symbol, uids in free.items()}
    given: dict[str, list[tuple[Injector, int]]] = {symbol: [] for symbol in free}
    for injector, width in sorted(blocks, key=lambda block: -block[1]):
        symbol = max(room, key=lambda name: room[name])
        if room[symbol] < width:
            raise ValueError(f"{data.height} rows are too few for {len(blocks)} errors")
        room[symbol] -= width
        given[symbol].append((injector, width))
    reserved: dict[str, list[int]] = {injector.name: [] for injector in chosen}
    for symbol, row in given.items():
        slack = room[symbol] // (len(row) + 1)
        at = 1 + slack
        for index in rng.permutation(len(row)):
            injector, width = row[index]
            reserved[injector.name].append(int(free[symbol][at * spacing]))
            at += width + slack
    return {name: sorted(uids) for name, uids in reserved.items()}


def _label(final: pl.DataFrame, found: Sequence[int | Absent]) -> tuple[Label, ...]:
    uids = sorted({item for item in found if isinstance(item, int)})
    rows = rows_at(final, uids).select("row", "symbol", pl.col("ts").to_physical().alias("ts_ns"))
    if rows["row"].null_count():
        raise ValueError("an injector marked a row that isn't in the data")
    labels = [
        Label(row=row, symbol=symbol, ts_ns=ts) for row, symbol, ts in rows.sort("row").rows()
    ]
    absent = {(item.symbol, item.ts_ns) for item in found if isinstance(item, Absent)}
    return (*labels, *(Label(row=None, symbol=s, ts_ns=ts) for s, ts in sorted(absent)))


def write(data: pl.DataFrame, labels: Labels, out: Path, labels_out: Path | None = None) -> None:
    """Save the data as Parquet or CSV, by its name, and the labels as JSON."""
    if out.suffix == ".csv":
        data.write_csv(out)
    else:
        data.write_parquet(out)
    if labels_out is not None:
        labels_out.write_text(labels.model_dump_json(indent=1) + "\n", encoding="utf-8")
