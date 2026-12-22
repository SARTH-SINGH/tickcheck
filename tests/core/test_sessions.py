"""Sessions on real dates, the same in both engines."""

from datetime import UTC, datetime
from typing import Any

import duckdb
import polars as pl
import pytest

import tickcheck
from tickcheck.config import Config, load_config
from tickcheck.model import ConfigError
from tickcheck.sessions import SessionTable

HOUR = 3600 * 10**9


def at(text: str) -> int:
    """ISO time in UTC to nanoseconds."""
    return int(datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp()) * 10**9


def table(sessions: Any, first: str, last: str) -> SessionTable:
    config = load_config({"kind": "trades", "sessions": sessions}).sessions
    assert config is not None
    return SessionTable.build(config, at(first), at(last))


def on(sessions: SessionTable, day: str) -> list[tuple[int, int]]:
    """The sessions that open on this UTC date."""
    start = at(day)
    rows = sessions.frame.filter(pl.col("open_ns").is_between(start, start + 24 * HOUR - 1))
    return [(o, c) for o, c, _ in rows.rows()]


def look_up(sessions: SessionTable, times: list[int | None]) -> pl.DataFrame:
    """What both engines find, after checking that they agree."""
    data = pl.DataFrame(
        {"row": range(len(times)), "ts_ns": times}, schema={"row": pl.Int64, "ts_ns": pl.Int64}
    )
    left = sessions.join_polars(data.lazy()).collect().sort("row")
    with duckdb.connect() as con:
        sessions.create_in(con)
        con.register("data", data)
        right = con.sql(f"SELECT * FROM ({sessions.join_sql('data')}) ORDER BY row").pl()
    assert left.schema == right.schema
    assert left.equals(right)
    for ts, elapsed in left.select("ts_ns", "open_time_ns").rows():
        if ts is not None:
            assert elapsed == sessions.open_time(ts)
    return left


NEW_YORK = {"timezone": "America/New_York", "hours": "09:30-16:00", "holidays": ["2026-11-26"]}
LONDON = {"timezone": "Europe/London", "hours": ["08:00-16:30"]}


@pytest.mark.parametrize("sessions", ["XNYS", NEW_YORK], ids=["calendar", "custom"])
def test_new_york_clock_change_on_8_march_2026(sessions: Any) -> None:
    got = table(sessions, "2026-03-06", "2026-03-10")
    assert on(got, "2026-03-06") == [(at("2026-03-06T14:30"), at("2026-03-06T21:00"))]
    assert on(got, "2026-03-09") == [(at("2026-03-09T13:30"), at("2026-03-09T20:00"))]
    # From an hour before Friday's close to an hour after Monday's open.
    found = look_up(got, [at("2026-03-06T20:00"), at("2026-03-09T14:30")])["open_time_ns"]
    assert found[1] - found[0] == 2 * HOUR


@pytest.mark.parametrize("sessions", ["XLON", LONDON], ids=["calendar", "custom"])
def test_london_clock_change_on_29_march_2026(sessions: Any) -> None:
    got = table(sessions, "2026-03-27", "2026-03-31")
    assert on(got, "2026-03-27") == [(at("2026-03-27T08:00"), at("2026-03-27T16:30"))]
    assert on(got, "2026-03-30") == [(at("2026-03-30T07:00"), at("2026-03-30T15:30"))]
    found = look_up(got, [at("2026-03-27T16:00"), at("2026-03-30T07:15")])["open_time_ns"]
    assert found[1] - found[0] == HOUR * 3 // 4


def test_new_york_half_day_after_thanksgiving_2026() -> None:
    got = table("XNYS", "2026-11-25", "2026-11-30")
    assert on(got, "2026-11-26") == []
    assert on(got, "2026-11-27") == [(at("2026-11-27T14:30"), at("2026-11-27T18:00"))]
    found = look_up(got, [at("2026-11-25T21:00"), at("2026-11-30T14:30")])["open_time_ns"]
    assert found[1] - found[0] == HOUR * 7 // 2


def test_tokyo_lunch_break_is_not_open_time() -> None:
    got = table("XTKS", "2026-03-02", "2026-03-02")
    morning, afternoon = on(got, "2026-03-02")
    assert morning == (at("2026-03-02T00:00"), at("2026-03-02T02:30"))
    assert afternoon == (at("2026-03-02T03:30"), at("2026-03-02T06:30"))
    found = look_up(got, [at("2026-03-02T02:15"), at("2026-03-02T03:00"), at("2026-03-02T03:45")])
    assert found["open_time_ns"].diff().to_list() == [None, HOUR // 4, HOUR // 4]


def test_exactly_at_open_and_at_close() -> None:
    got = table("XNYS", "2026-03-09", "2026-03-09")
    opened, closed = at("2026-03-09T13:30"), at("2026-03-09T20:00")
    found = look_up(got, [opened - 1, opened, closed - 1, closed, closed + 1])
    assert found["open_ns"][0] < opened  # Still the session before.
    assert found["open_ns"].to_list()[1:] == [opened] * 4
    elapsed = [value - found["open_time_ns"][1] for value in found["open_time_ns"]]
    assert elapsed == [0, 0, closed - opened - 1, closed - opened, closed - opened]


def test_custom_hours_over_midnight_and_around_the_clock() -> None:
    week = ["sun", "mon", "tue", "wed", "thu"]
    futures = {"timezone": "America/Chicago", "hours": "17:00-16:00", "days": week}
    got = table(futures, "2026-03-02", "2026-03-03")
    assert on(got, "2026-03-02") == [(at("2026-03-02T23:00"), at("2026-03-03T22:00"))]
    days = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    always = table(
        {"timezone": "UTC", "hours": "00:00-00:00", "days": days}, "2026-03-01", "2026-03-02"
    )
    found = look_up(always, [at("2026-03-01T01:00"), at("2026-03-04T01:00")])["open_time_ns"]
    assert found[1] - found[0] == 72 * HOUR


def test_holidays_and_days_of_the_week() -> None:
    got = table({**NEW_YORK, "days": ["thu", "fri"]}, "2026-11-23", "2026-11-28")
    assert on(got, "2026-11-25") == []
    assert on(got, "2026-11-26") == []
    assert len(on(got, "2026-11-27")) == 1


def test_nulls_unordered_times_and_times_before_the_table() -> None:
    got = SessionTable.of([(10, 20), (30, 35)], -100, 100)
    found = look_up(got, [40, None, 5, 31, 20, 25, 10])
    assert found["open_time_ns"].to_list() == [15, None, 0, 11, 10, 10, 0]
    assert found["close_ns"].to_list() == [35, None, None, 35, 20, 20, 20]


ALWAYS = {
    "timezone": "UTC",
    "hours": "00:00-00:00",
    "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
}
GOOD = [at("2026-03-09T01:00"), at("2026-03-09T14:30"), at("2026-03-10T14:45")]
BAD = {
    "zero": [0],
    "milliseconds stored as nanoseconds": [ts // 10**6 for ts in GOOD],
    "the smallest": [-(2**63)],
    "the largest": [2**63 - 1],
    "both ends": [-(2**63), 2**63 - 1],
}


@pytest.mark.parametrize("bad", BAD.values(), ids=BAD)
@pytest.mark.parametrize(
    "sessions",
    ["XTKS", "XHKG", "XNYS", "24/7", NEW_YORK, ALWAYS],
    ids=lambda s: s if isinstance(s, str) else s["timezone"],
)
def test_bad_times_do_not_disturb_the_others(sessions: Any, bad: list[int]) -> None:
    """One broken time must be reported by a check, not end the run."""
    config = load_config({"kind": "trades", "sessions": sessions}).sessions
    assert config is not None
    alone = look_up(SessionTable.build(config, GOOD[0], GOOD[-1]), [*GOOD])
    times = [*GOOD, *bad]
    with_bad = look_up(SessionTable.build(config, min(times), max(times)), [*times])
    columns = ["open_ns", "close_ns"]
    assert with_bad.head(len(GOOD)).select(columns).equals(alone.select(columns))
    differences = pl.col("open_time_ns").diff()
    assert with_bad.head(len(GOOD)).select(differences).equals(alone.select(differences))

    trades = pl.DataFrame({"ts": times}).with_columns(symbol=pl.lit("A"), price=1.0, size=1.0)
    run_config = {
        "kind": "trades",
        "ts_unit": "ns",
        "sessions": sessions,
        "checks": {"nonpositive_values": None},
    }
    reports = [
        tickcheck.run(trades, run_config, backend=backend).model_dump(exclude={"backend"})
        for backend in ("polars", "duckdb")
    ]
    assert reports[0] == reports[1]
    assert reports[0]["results"][0]["status"] == "pass"


@pytest.mark.parametrize("times", [[], [None, None]], ids=["empty", "no times"])
@pytest.mark.parametrize("backend", ["polars", "duckdb"])
@pytest.mark.parametrize("sessions", ["XTKS", "XHKG", "XNYS", ALWAYS], ids=str)
def test_data_without_any_time(sessions: Any, backend: Any, times: list[None]) -> None:
    schema = {"ts": pl.Int64, "symbol": pl.String, "price": pl.Float64, "size": pl.Float64}
    n = len(times)
    columns = {"ts": times, "symbol": ["A"] * n, "price": [None] * n, "size": [None] * n}
    config = {
        "kind": "trades",
        "ts_unit": "ns",
        "sessions": sessions,
        "checks": {"nonpositive_values": None},
    }
    report = tickcheck.run(pl.DataFrame(columns, schema=schema), config, backend=backend)
    assert [result.status for result in report.results] == ["skipped"]


def test_times_the_calendar_does_not_know_count_as_closed() -> None:
    config = load_config({"kind": "trades", "sessions": "XTKS"}).sessions
    assert config is not None
    early, late = at("1990-03-05T01:00"), at("2150-03-05T01:00")
    found = look_up(SessionTable.build(config, early, late), [early, GOOD[0], late])
    assert found["open_ns"][0] is None  # Tokyo's calendar starts in 1997.
    assert found["open_time_ns"][0] == 0
    assert found["open_ns"][1] <= GOOD[0] < found["close_ns"][1]
    assert found["close_ns"][2] < at("2100-01-01")
    nothing = SessionTable.build(config, early, early + 1)
    assert look_up(nothing, [early])["open_time_ns"].to_list() == [0]


def test_no_sessions_at_all() -> None:
    got = SessionTable.of([], -100, 100)
    assert look_up(got, [1, None])["open_time_ns"].to_list() == [0, None]


def test_a_moment_the_table_does_not_cover_is_refused() -> None:
    got = table("XNYS", "2026-03-09", "2026-03-09")
    with pytest.raises(ConfigError, match="too far"):
        got.open_time(at("2027-01-01"))


def test_overlapping_hours_are_refused() -> None:
    both = {"timezone": "UTC", "hours": ["09:00-12:00", "11:00-13:00"]}
    with pytest.raises(ConfigError, match="overlap"):
        table(both, "2026-03-09", "2026-03-09")


@pytest.mark.parametrize(
    ("sessions", "expected"),
    [
        ({"calendar": "XNYS", "hours": "1"}, "unknown key 'hours' in sessions"),
        ({"timezone": "UTC"}, "missing key 'hours' in sessions"),
        ({"timezone": "Mars/Base", "hours": "09:00-10:00"}, "Mars/Base"),
        ({"timezone": "UTC", "hours": "9-10"}, "09:30-16:00"),
        ({"timezone": "UTC", "hours": "09:00-10:00", "days": ["funday"]}, "sessions.days.0"),
        (5, "calendar code"),
    ],
)
def test_mistakes_in_the_config(sessions: Any, expected: str) -> None:
    with pytest.raises(ConfigError) as caught:
        load_config({"kind": "trades", "sessions": sessions})
    assert expected in str(caught.value)


def test_an_unknown_calendar_is_named() -> None:
    with pytest.raises(ConfigError, match="NOPE"):
        table("NOPE", "2026-03-09", "2026-03-09")


def test_a_config_with_sessions_validates_again() -> None:
    config = load_config({"kind": "trades", "sessions": "XNYS"})
    assert Config.model_validate(config.model_dump()) == config
