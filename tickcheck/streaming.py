"""Checks data that arrives in chunks, with the same result as for all of it at once.

No check knows about chunks. Each one says in `lookback` which other rows decide about a row, and
gets those together with the new rows. The rows are kept in Polars for both engines, so there is
one way of keeping them and not two.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any

import polars as pl

from tickcheck.checks.base import AnyCheck, Context, Everything, Keys, Lookback, Rows
from tickcheck.config import Config
from tickcheck.model import COLUMNS, Backend, DataError, Kind, Severity
from tickcheck.normalize import Data, DataInfo, normalize_polars
from tickcheck.params import CheckParams
from tickcheck.report import Report
from tickcheck.runner import (
    Engine,
    Found,
    build_report,
    can_judge,
    context,
    in_order,
    no_violations,
    plan,
    refuse_problems,
    result_of,
)
from tickcheck.sessions import SessionTable


class Stream:
    """Checks data chunk by chunk.

        stream = Stream("checks.yaml")
        for path in paths:
            stream.add(path)
        report = stream.report()

    After any number of chunks, `report` gives what `tickcheck.run` gives for all of them so far
    as one piece of data. Rows are numbered through all chunks, and a column that a chunk doesn't
    have counts as empty there.

    Checks that compare a row with a fixed number of earlier ones only keep those. For the others,
    such as `duplicate_rows`, all data so far stays in memory.
    """

    def __init__(
        self, config: Config | Mapping[str, Any] | str | Path, *, backend: Backend = "polars"
    ) -> None:
        self._config, planned = plan(config)
        self._backend = backend
        self._engine = Engine(backend)
        self._progress = [_Progress(*item) for item in planned]
        self._history = _History(self._config.kind)
        self._info = DataInfo(self._config.ts_unit or "ns", 0, 0, None, None)
        self._symbols: set[str] = set()
        self._sessions: SessionTable | None = None

    @property
    def rows_kept(self) -> int:
        """How many rows are in memory, counted once for each check that keeps its own."""
        return self._history.rows + sum(one.carried_rows for one in self._progress)

    def add(self, data: Data) -> None:
        """Check the next chunk, in any form that `tickcheck.run` takes.

        Raises `DataError` when it can't be read. The stream is then as it was before.
        """
        frame, info = normalize_polars(data, self._config)
        rows = frame.with_columns(pl.col("row") + self._info.rows).collect()
        symbols = self._symbols | set(rows["symbol"].drop_nulls().unique())
        after = self._extended(info, len(symbols))
        sessions = self._sessions_for(after)
        ctx = Context(self._config.kind, after.ts_unit, sessions)
        if self._info.rows == 0:
            self._refuse_problems(ctx)

        self._info, self._symbols, self._sessions = after, symbols, sessions
        for one in self._progress:
            one.advance(rows, self._history, self._engine, ctx)
        if any(one.needs_history for one in self._progress):
            self._history.add(rows)
        else:
            self._history = _History(self._config.kind)

    def report(self) -> Report:
        """The report about all chunks so far."""
        ctx = context(self._config, self._info)
        for one in self._progress:
            refuse_problems(one.check, one.params, ctx)
        results = tuple(
            result_of(
                partial(one.found, self._history, self._engine, ctx),
                self._info.rows,
                one.check,
                one.params,
                one.severity,
            )
            for one in self._progress
        )
        return build_report(self._config.kind, self._backend, self._info, results)

    def _extended(self, new: DataInfo, symbols: int) -> DataInfo:
        """What is known about all data once the chunk that `new` describes is part of it."""
        old = self._info
        unit = old.ts_unit
        if new.first_ts_ns is not None:  # Without any time, the unit means nothing.
            if old.first_ts_ns is not None and new.ts_unit != unit:
                raise DataError(f"the times are in {new.ts_unit}, but in {unit} in earlier chunks")
            unit = new.ts_unit
        firsts = [t for t in (old.first_ts_ns, new.first_ts_ns) if t is not None]
        lasts = [t for t in (old.last_ts_ns, new.last_ts_ns) if t is not None]
        return DataInfo(
            unit,
            old.rows + new.rows,
            symbols,
            min(firsts, default=None),
            max(lasts, default=None),
        )

    def _sessions_for(self, info: DataInfo) -> SessionTable | None:
        """Sessions for all times so far. Making them is slow, so only when some are missing."""
        table = self._sessions
        if self._config.sessions is None:
            return None
        first, last = info.first_ts_ns or 0, info.last_ts_ns or 0
        if table is not None and last < table.last_ns:
            opens = table.frame["open_ns"]
            if first == self._info.first_ts_ns:
                return table
            if first >= table.first_ns and len(opens) and opens[0] <= first:
                return table
        return SessionTable.build(self._config.sessions, first, last)

    def _refuse_problems(self, ctx: Context) -> None:
        """Find mistakes in the config with the first chunk and not after the last one."""
        if ctx.sessions is not None:
            # A moment that is too far from these times may be fine once there are later ones.
            ctx = replace(ctx, sessions=replace(ctx.sessions, first_ns=-(2**63), last_ns=2**63 - 1))
        for one in self._progress:
            refuse_problems(one.check, one.params, ctx)


@dataclass
class _Progress:
    """One check, and what it knows after the chunks so far."""

    check: AnyCheck
    params: CheckParams
    severity: Severity
    checked: int = 0
    parts: list[pl.DataFrame] = field(default_factory=list)
    """What it found, in several tables."""
    carried: pl.DataFrame | None = None
    """The earlier rows that decide about the next ones, when their number is fixed."""
    error: Exception | None = None

    def __post_init__(self) -> None:
        self.lookback: Lookback = Rows(0)
        try:
            lookback = self.check.lookback(self.params)
            if not isinstance(lookback, Rows | Keys | Everything):
                raise TypeError(
                    f"the lookback of {self.check.name} is {lookback!r}, "
                    "not Rows, Keys or Everything"
                )
            self.lookback = lookback
        except Exception as error:  # It becomes the result of this check.
            self.error = error

    @property
    def needs_history(self) -> bool:
        return self.error is None and not isinstance(self.lookback, Rows)

    @property
    def carried_rows(self) -> int:
        return 0 if self.carried is None else self.carried.height

    def advance(
        self, rows: pl.DataFrame, history: "_History", engine: Engine, ctx: Context
    ) -> None:
        if self.error is not None or isinstance(self.lookback, Everything):
            return
        try:
            self._advance(rows, history, engine, ctx, self.lookback)
        except Exception as error:  # It becomes the result of this check.
            self.error, self.carried, self.parts = error, None, []

    def _advance(
        self,
        rows: pl.DataFrame,
        history: "_History",
        engine: Engine,
        ctx: Context,
        lookback: Rows | Keys,
    ) -> None:
        new = self._judged(rows, ctx)
        self.checked += new.height
        if new.is_empty():
            return
        if isinstance(lookback, Rows):
            both = new if self.carried is None else pl.concat([self.carried, new])
            found = self._find(both, engine, ctx).filter(pl.col("row") >= new["row"][0])
            if lookback.count:
                last = both.group_by(lookback.by, maintain_order=True).tail(lookback.count)
                self.carried = last.select(both.columns).sort("row")
        else:
            columns = list(lookback.columns)
            old = self._judged(history.like(new.select(columns).unique(), columns), ctx)
            both = pl.concat([old, new])
            found = self._find(both, engine, ctx)
            if old.height and self.parts:
                # The new rows may have changed what was found in the old ones: a snapshot that
                # goes on in this chunk can have another best price now.
                again = pl.concat(self.parts).join(old.select("row"), on="row", how="anti")
                self.parts = [again]
        if found.height:
            self.parts.append(found)

    def _judged(self, rows: pl.DataFrame, ctx: Context) -> pl.DataFrame:
        needs = self.check.needs(self.params, ctx), self.check.needs_any(self.params, ctx)
        return rows.filter(can_judge(*needs)) if any(needs) else rows

    def _find(self, rows: pl.DataFrame, engine: Engine, ctx: Context) -> pl.DataFrame:
        found = engine.find(rows, self.check, self.params, ctx).violations
        if found["row"].null_count():
            raise TypeError(
                f"{self.check.name} found something without a row. "
                "That needs the lookback Everything()"
            )
        return found

    def found(self, history: "_History", engine: Engine, ctx: Context) -> Found:
        """Everything found so far, as from a run on all rows."""
        if self.error is not None:
            raise self.error
        if isinstance(self.lookback, Everything):
            return engine.find(history.all(), self.check, self.params, ctx)
        if not self.parts:
            return Found(no_violations(self.check), self.checked)
        return Found(in_order(pl.concat(self.parts)), self.checked)


@dataclass(frozen=True)
class _Part:
    """One chunk of the past, and which times are in it."""

    rows: pl.DataFrame
    first: int | None
    last: int | None
    has_null: bool

    @classmethod
    def of(cls, rows: pl.DataFrame) -> "_Part":
        first, last, nulls = rows.select(
            pl.col("ts_ns").min(),
            pl.col("ts_ns").max().alias("last"),
            pl.col("ts_ns").null_count().alias("nulls"),
        ).row(0)
        return cls(rows, first, last, nulls > 0)

    def may_share_times(self, other: "_Part") -> bool:
        if self.has_null and other.has_null:
            return True
        if self.first is None or self.last is None or other.first is None or other.last is None:
            return False
        return self.first <= other.last and other.first <= self.last


class _History:
    """All rows of the earlier chunks."""

    def __init__(self, kind: Kind) -> None:
        always = {"row": pl.Int64(), "ts_ns": pl.Int64(), "symbol": pl.String()}
        columns: dict[str, pl.DataType] = {**always, **COLUMNS[kind]}
        self._nothing = pl.DataFrame(schema=columns)
        self._parts: list[_Part] = []
        self.rows = 0

    def add(self, rows: pl.DataFrame) -> None:
        if rows.height:
            self._parts.append(_Part.of(rows))
            self.rows += rows.height

    def all(self) -> pl.DataFrame:
        return pl.concat([self._nothing, *(part.rows for part in self._parts)])

    def like(self, wanted: pl.DataFrame, columns: list[str]) -> pl.DataFrame:
        """The rows with the values of a row of `wanted` in these columns."""
        parts = self._parts
        if "ts_ns" in columns:
            # Chunks mostly follow one another in time, so few of them have any such row.
            times = _Part.of(wanted)
            parts = [part for part in parts if part.may_share_times(times)]
        rows = pl.concat([self._nothing, *(part.rows for part in parts)])
        return rows.join(wanted, on=columns, how="semi", nulls_equal=True).sort("row")
