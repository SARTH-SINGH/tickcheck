"""When a market is open. The only module that uses `exchange_calendars`.

Sessions become a small table of open and close times, and both engines look times up in it.
A session includes its open and excludes its close. A lunch break splits a day in two.

Sessions are known from 1900 to 2100, or for as much of that as the exchange's calendar covers.
At any other time the market counts as closed, so that one broken time in the data can be
reported by a check and doesn't end the run.
"""

from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import cached_property
from typing import TYPE_CHECKING, Final
from zoneinfo import ZoneInfo

import polars as pl

from tickcheck.config import CalendarSessions, CustomSessions, Weekday
from tickcheck.model import NS_PER_UNIT, ConfigError, format_ts

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection

SESSIONS_TABLE: Final = "tickcheck_sessions"

_DAY = NS_PER_UNIT["d"]
_WEEKDAYS: Final[tuple[Weekday, ...]] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
# Enough that times in the data have a session before them, even after the longest holidays.
_BEFORE, _AFTER = timedelta(days=21), timedelta(days=35)
# All of what 64 bits can hold would be 585 years, and the open time of a market that never
# closes would no longer fit.
_EARLIEST, _LATEST = date(1900, 1, 1), date(2100, 1, 1)


@dataclass(frozen=True)
class SessionTable:
    """Sessions in order, none overlapping.

    `open_ns` and `close_ns` bound each one, and `open_before_ns` is the open time in all
    earlier ones. Open time up to any moment is then one lookup and one sum.
    """

    frame: pl.DataFrame
    first_ns: int
    """The table knows every session from here"""
    last_ns: int
    """up to here."""

    @classmethod
    def build(
        cls, config: CalendarSessions | CustomSessions, first_ns: int, last_ns: int
    ) -> "SessionTable":
        """The sessions around data whose earliest and latest times are these.

        What it says about a time in the data doesn't depend on the other times: there is a session
        before each one, unless the market never opened before it.
        """
        start = _date(first_ns) - _BEFORE
        end = _date(last_ns) + _AFTER
        known = max(start, _EARLIEST), min(end, _LATEST)
        bounds = _bounds(config, *known)
        if known[0] > _EARLIEST and not any(opened <= first_ns for opened, _ in bounds):
            bounds = _bounds(config, _EARLIEST, known[1])
        return cls.of(bounds, _midnight(start), _midnight(end))

    @classmethod
    def of(cls, bounds: Iterable[tuple[int, int]], first_ns: int, last_ns: int) -> "SessionTable":
        """A table from (open, close) pairs."""
        bounds = sorted(bounds)
        rows, total, previous = [], 0, None
        for opened, closed in bounds:
            if closed <= opened or (previous is not None and opened < previous):
                raise ConfigError(f"sessions overlap at {format_ts(opened)}")
            rows.append((opened, closed, total))
            total += closed - opened
            previous = closed
        schema = {"open_ns": pl.Int64, "close_ns": pl.Int64, "open_before_ns": pl.Int64}
        return cls(pl.DataFrame(rows, schema=schema, orient="row"), first_ns, last_ns)

    def join_polars(self, data: pl.LazyFrame, ts: str = "ts_ns") -> pl.LazyFrame:
        """Add `open_ns` and `close_ns` of the last session opened by `ts`, and `open_time_ns`.

        `open_time_ns` is how long the market has been open up to `ts`, counted from the start of
        the table. Only differences between two of them mean something. Before the first session
        the bounds are null and the open time is 0. A null `ts` gives nulls.
        """
        opens = self.frame["open_ns"]
        found = pl.col(ts).map_batches(
            lambda times: _last_opened(opens, times), return_dtype=pl.Int64, is_elementwise=True
        )
        sessions = self.frame.lazy().with_row_index("_session").cast({"_session": pl.Int64})
        joined = data.with_columns(_session=found).join(
            sessions, on="_session", how="left", maintain_order="left"
        )
        until = pl.min_horizontal(pl.col(ts), pl.col("close_ns")) - pl.col("open_ns")
        elapsed = (pl.col("open_before_ns") + until).fill_null(0)
        return joined.with_columns(
            open_time_ns=pl.when(pl.col(ts).is_not_null()).then(elapsed)
        ).drop("_session", "open_before_ns")

    def join_sql(self, source: str, ts: str = "ts_ns") -> str:
        """The SQL twin of `join_polars`, as a query over the table or bracketed query `source`."""
        return f"""
            SELECT d.*, s.open_ns, s.close_ns,
                CASE WHEN d.{ts} IS NOT NULL THEN coalesce(
                    s.open_before_ns + (least(d.{ts}, s.close_ns) - s.open_ns), 0
                ) END AS open_time_ns
            FROM {source} AS d ASOF LEFT JOIN {SESSIONS_TABLE} AS s ON d.{ts} >= s.open_ns
        """

    def create_in(self, con: "DuckDBPyConnection") -> None:
        """Make the table `join_sql` reads."""
        con.register("_sessions_input", self.frame)
        try:
            con.execute(
                f"CREATE OR REPLACE TABLE {SESSIONS_TABLE} AS SELECT * FROM _sessions_input"
            )
        finally:
            con.unregister("_sessions_input")

    def open_time(self, ts_ns: int) -> int:
        """`open_time_ns` for one moment, such as the end of a recording."""
        if not self.first_ns <= ts_ns < self.last_ns:
            known = f"{format_ts(self.first_ns)} to {format_ts(self.last_ns)}"
            raise ConfigError(
                f"{format_ts(ts_ns)} is too far from the data. Sessions are known from {known}"
            )
        at = bisect_right(self._opens, ts_ns) - 1
        if at < 0:
            return 0
        opened, closed, before = self.frame.row(at)
        return int(before + min(ts_ns, closed) - opened)

    @cached_property
    def _opens(self) -> list[int]:
        return self.frame["open_ns"].to_list()


def _last_opened(opens: pl.Series, times: pl.Series) -> pl.Series:
    found = opens.search_sorted(times, side="right").cast(pl.Int64) - 1
    return found.set(times.is_null(), None)


def _bounds(
    config: CalendarSessions | CustomSessions, start: date, end: date
) -> list[tuple[int, int]]:
    if isinstance(config, CalendarSessions):
        return _from_calendar(config.calendar, start, end)
    return _from_hours(config, start, end)


def _from_calendar(code: str, start: date, end: date) -> list[tuple[int, int]]:
    import exchange_calendars  # Slow to import, so only when a config asks for it.
    from exchange_calendars.errors import CalendarError, NoSessionsError

    try:
        try:
            calendar = exchange_calendars.get_calendar(code, start=str(start), end=str(end))
        except NoSessionsError:
            return []
        except ValueError:  # Some calendars only know certain years.
            whole_calendar = exchange_calendars.get_calendar(code)
            first, last = whole_calendar.bound_min(), whole_calendar.bound_max()
            narrowed = (
                start if first is None else max(start, first.date()),
                end if last is None else min(end, last.date()),
            )
            if narrowed[0] >= narrowed[1]:
                return []
            if narrowed == (start, end):
                raise
            return _from_calendar(code, *narrowed)
    except (CalendarError, ValueError) as error:
        raise ConfigError(f"sessions: calendar {code!r}: {error}") from error
    times = {
        name: calendar.schedule[name].dt.as_unit("ns")
        for name in ("open", "break_start", "break_end", "close")
    }
    has_break = times["break_start"].notna().tolist()
    whole = {name: column.astype("int64").tolist() for name, column in times.items()}
    bounds = []
    for at, broken in enumerate(has_break):
        if broken:
            bounds.append((whole["open"][at], whole["break_start"][at]))
            bounds.append((whole["break_end"][at], whole["close"][at]))
        else:
            bounds.append((whole["open"][at], whole["close"][at]))
    return bounds


def _from_hours(config: CustomSessions, start: date, end: date) -> list[tuple[int, int]]:
    zone = ZoneInfo(config.timezone)
    hours = []
    for item in config.hours:
        opened, closed = (time.fromisoformat(part) for part in item.split("-"))
        hours.append((opened, closed, timedelta(days=closed <= opened)))
    bounds = []
    for offset in range((end - start).days):
        day = start + timedelta(days=offset)
        if _WEEKDAYS[day.weekday()] not in config.days or day in config.holidays:
            continue
        for opened, closed, later in hours:
            bounds.append((_ns(day, opened, zone), _ns(day + later, closed, zone)))
    return bounds


def _date(ts_ns: int) -> date:
    return datetime.fromtimestamp(ts_ns // 10**9, UTC).date()


def _midnight(day: date) -> int:
    return (day - date(1970, 1, 1)).days * _DAY


def _ns(day: date, at: time, zone: ZoneInfo) -> int:
    return int(datetime.combine(day, at, zone).timestamp()) * 10**9
