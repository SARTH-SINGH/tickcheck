"""What a check is.

A check finds the rows that break one rule. It has the rule twice, once for each engine, and
both must return exactly the same table. Counting, sorting, sampling and skipping rows happen
in the runner, once for every check.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Generic, TypeAlias, TypeVar

import polars as pl

from tickcheck.model import Kind, Scalar, TimeUnit
from tickcheck.params import CheckParams
from tickcheck.sessions import SessionTable

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection, DuckDBPyRelation


@dataclass(frozen=True)
class Context:
    """What a check may know about the run besides the rows."""

    kind: Kind
    ts_unit: TimeUnit
    """The unit the input stored its times in: d, s, ms, us or ns."""
    sessions: SessionTable | None = None
    """When the market is open, if the config says so."""


@dataclass(frozen=True)
class Rows:
    """A row is judged by looking at this many earlier rows with the same values in `by`."""

    count: int
    by: tuple[str, ...] = ("symbol",)


@dataclass(frozen=True)
class Keys:
    """A row is judged by looking at all other rows with the same values in these columns.

    All earlier rows have to be kept for that, so use `Rows` where a fixed number is enough.
    """

    columns: tuple[str, ...]


@dataclass(frozen=True)
class Everything:
    """The rule is about the data as a whole. Only such a check may find something that has no
    `row`."""


Lookback: TypeAlias = Rows | Keys | Everything

P = TypeVar("P", bound=CheckParams)


class Check(ABC, Generic[P]):
    """One rule about market data.

    The runner passes a check only the rows it can judge: those with a value in every column of
    `needs`, and in at least one of `needs_any`. The others count as skipped. So the "previous
    row" is the previous one that could be judged, in the order of `row`.

    The docstring of a check is its definition for users: `tickcheck explain` prints it.
    """

    name: ClassVar[str]
    kinds: ClassVar[frozenset[Kind]]
    fields: ClassVar[Mapping[str, pl.DataType]] = {}
    """The columns a violation has after `row`, `symbol` and `ts_ns`.

    Only Int64, Float64, String and Boolean. Numbers stay numbers; `describe` makes the text.
    """
    Params: type[P]

    def needs(self, params: P, ctx: Context) -> tuple[str, ...]:
        """Columns that must all have a value."""
        return ()

    def needs_any(self, params: P, ctx: Context) -> tuple[str, ...]:
        """Columns of which at least one must have a value."""
        return ()

    def problem(self, params: P, ctx: Context) -> str | None:
        """Why these parameters can't be used on this data, such as a column it doesn't have."""
        return None

    @abstractmethod
    def lookback(self, params: P) -> Lookback:
        """Which other rows decide about a row. Data that arrives in chunks relies on it."""

    @abstractmethod
    def polars(self, data: pl.LazyFrame, params: P, ctx: Context) -> pl.LazyFrame:
        """The violations, one line each, in any order."""

    @abstractmethod
    def duckdb(
        self, con: "DuckDBPyConnection", table: str, params: P, ctx: Context
    ) -> "DuckDBPyRelation":
        """The same violations from `table`. Return `con.sql(...)`."""

    @abstractmethod
    def describe(self, violation: Mapping[str, Scalar]) -> str:
        """One violation in words, such as `expected 101, received 103`."""


AnyCheck: TypeAlias = Check[CheckParams]
