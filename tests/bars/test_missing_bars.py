"""`missing_bars`, on both engines and on real dates."""

import random
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import exchange_calendars
import polars as pl
import pytest
from conftest import Finder

import tickcheck
from tickcheck.checks import get_check
from tickcheck.model import Backend, ConfigError
from tickcheck.synth import Label, Labels

SECOND = 10**9
MINUTE = 60 * SECOND
HOUR = 60 * MINUTE
DAY = 24 * HOUR
Hole = tuple[int, int]
SCORE = Path(__file__).parents[2] / "scripts" / "score.py"


def at(text: str) -> int:
    """ISO time in UTC to nanoseconds."""
    return int(datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp()) * SECOND


def bars(times: list[int | None], symbols: str | None = None) -> pl.DataFrame:
    data = pl.DataFrame({"ts": times}, schema={"ts": pl.Int64})
    names = pl.Series(list(symbols or "A" * len(times)), dtype=pl.String)
    prices = {name: pl.lit(1.0) for name in ("open", "high", "low", "close", "volume")}
    return data.with_columns(symbol=names, **prices)


def holes(find: Finder, times: list[int | None], sessions: Any, **params: str) -> list[Hole]:
    """The first missing time and the number of missing bars, for each hole."""
    found = find("missing_bars", bars(times), kind="bars", sessions=sessions, **params)
    assert all(v["row"] is None for v in found)
    return [(v["ts_ns"], v["missing"]) for v in found]


def grid(calendar: str, first: str, last: str, step: int) -> list[int]:
    """Every bar of an exchange from one date to another, straight from its calendar."""
    # A calendar has to be longer than a day.
    after = str(date.fromisoformat(last) + timedelta(days=7))
    schedule = exchange_calendars.get_calendar(calendar, start=first, end=after).schedule
    times: list[int] = []
    for day in schedule[first:last].itertuples():
        opened, closed = (int(end.timestamp()) * SECOND for end in (day.open, day.close))
        times += range(opened, closed, step)
    return times


def without(times: list[int], *gone: int) -> list[int | None]:
    assert set(gone) <= set(times)
    return [time for time in times if time not in gone]


# ---------------------------------------------------------------- intraday


@pytest.mark.parametrize("step", [MINUTE, 5 * MINUTE, 30 * MINUTE, HOUR])
@pytest.mark.parametrize(
    ("calendar", "first", "last"),
    [
        ("XNYS", "2026-03-05", "2026-03-11"),
        ("XNYS", "2026-10-29", "2026-11-04"),
        ("XNYS", "2026-11-24", "2026-12-01"),
        ("XLON", "2026-03-26", "2026-04-08"),
        ("24/7", "2026-03-07", "2026-03-09"),
    ],
    ids=["clocks forward", "clocks back", "holiday and half day", "london", "always open"],
)
def test_nothing_is_missing(find: Finder, calendar: str, first: str, last: str, step: int) -> None:
    assert holes(find, [*grid(calendar, first, last, step)], calendar) == []


def test_one_and_several_missing_bars(find: Finder) -> None:
    times = grid("XNYS", "2026-03-06", "2026-03-06", MINUTE)
    gone = [times[3], *times[10:15]]
    assert holes(find, without(times, *gone), "XNYS") == [(times[3], 1), (times[10], 5)]


@pytest.mark.parametrize("step", [MINUTE, HOUR])
def test_a_whole_missing_session(find: Finder, step: int) -> None:
    times = grid("XNYS", "2026-03-06", "2026-03-10", step)
    monday = [time for time in times if at("2026-03-09") <= time < at("2026-03-10")]
    assert monday[0] == at("2026-03-09T13:30")
    assert holes(find, without(times, *monday), "XNYS") == [(monday[0], len(monday))]


@pytest.mark.parametrize("step", [MINUTE, HOUR])
def test_the_last_bar_of_a_half_day(find: Finder, step: int) -> None:
    times = grid("XNYS", "2026-11-25", "2026-11-30", step)
    last = max(time for time in times if time < at("2026-11-28"))
    assert last == at("2026-11-27T18:00") - (step if step == MINUTE else HOUR // 2)
    assert holes(find, without(times, last), "XNYS") == [(last, 1)]


@pytest.mark.parametrize("step", [MINUTE, HOUR])
def test_the_ends_of_the_days_around_a_clock_change(find: Finder, step: int) -> None:
    times = grid("XNYS", "2026-03-06", "2026-03-09", step)
    monday = at("2026-03-09T13:30")
    friday = max(time for time in times if time < at("2026-03-07"))
    assert holes(find, without(times, monday), "XNYS") == [(monday, 1)]
    # From the last bar of Friday to the first of Monday is one hole of two bars.
    assert holes(find, without(times, friday, monday), "XNYS") == [(friday, 2)]


def test_a_day_with_23_hours(find: Finder) -> None:
    """Sunday 8 March 2026, on a market that is open around the clock in New York time."""
    week = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    sessions = {"timezone": "America/New_York", "hours": "00:00-00:00", "days": week}
    times = [*range(at("2026-03-07T05:00"), at("2026-03-10T04:00"), HOUR)]
    assert holes(find, [*times], sessions) == []
    assert holes(find, without(times, at("2026-03-08T07:00")), sessions) == [
        (at("2026-03-08T07:00"), 1)
    ]


def test_the_lunch_break_in_tokyo(find: Finder) -> None:
    morning = [*range(at("2026-03-02T00:00"), at("2026-03-02T02:30"), MINUTE)]
    afternoon = [*range(at("2026-03-02T03:30"), at("2026-03-02T06:30"), MINUTE)]
    assert holes(find, [*morning, *afternoon], "XTKS") == []
    assert holes(find, [*morning[:-1], *afternoon[1:]], "XTKS") == [(morning[-1], 2)]


# ---------------------------------------------------------------- daily

DAYS = ["2026-03-04", "2026-03-05", "2026-03-06", "2026-03-09", "2026-03-10", "2026-03-11"]


@pytest.mark.parametrize("stamp", [0, 5 * HOUR, 14 * HOUR + 30 * MINUTE, 20 * HOUR - 1])
def test_daily_bars_with_any_usual_time(find: Finder, stamp: int) -> None:
    """UTC midnight, local midnight, about the open, and just before the close."""
    times = [at(day) + stamp for day in DAYS]
    assert holes(find, [*times], "XNYS") == []
    assert holes(find, without(times, times[3]), "XNYS") == [(at("2026-03-09T13:30"), 1)]
    assert holes(find, without(times, *times[2:4]), "XNYS") == [(at("2026-03-06T14:30"), 2)]


@pytest.mark.parametrize(
    ("calendar", "opens"),
    [("XTKS", "2026-03-10T00:00"), ("XASX", "2026-03-09T23:00"), ("CMES", "2026-03-09T22:00")],
)
def test_daily_bars_of_markets_that_open_around_utc_midnight(
    find: Finder, calendar: str, opens: str
) -> None:
    times = [at(day) for day in DAYS]
    assert holes(find, [*times], calendar) == []
    assert holes(find, without(times, times[4]), calendar) == [(at(opens), 1)]


def test_a_daily_bar_on_a_day_off_does_not_stand_in_for_another(find: Finder) -> None:
    times = [at(day) for day in DAYS]
    times[3] = at("2026-03-07")  # Saturday instead of Monday
    assert holes(find, [*times], "XNYS") == [(at("2026-03-09T13:30"), 1)]


def test_a_year_of_daily_bars(find: Finder) -> None:
    schedule = exchange_calendars.get_calendar("XNYS", start="2026-01-01", end="2026-12-31")
    days = [at(str(day.date())) for day in schedule.sessions]
    assert holes(find, [*days], "XNYS") == []
    every = [at("2026-01-01") + n * DAY for n in range(365)]
    assert holes(find, [*every], "24/7") == []
    # Held against a market that never closes, every weekend and holiday is a hole.
    off = {date(2026, 1, 1) + timedelta(days=n) for n in range(365)} - {
        day.date() for day in schedule.sessions
    }
    found = holes(find, [*days], "24/7")
    assert sum(count for _, count in found) == len([d for d in off if d > date(2026, 1, 1)])


# ---------------------------------------------------------------- the length of a bar


def test_the_usual_step_is_found_even_with_many_holes(find: Finder) -> None:
    times = grid("XNYS", "2026-03-06", "2026-03-06", MINUTE)
    kept = [time for n, time in enumerate(times) if n % 3]  # Steps of 1 and 2 minutes, as often
    found = find("missing_bars", bars([*kept]), kind="bars", sessions="XNYS")
    assert len(found) == 129
    assert {v["interval_ns"] for v in found} == {MINUTE}


def test_a_length_that_is_given_wins(find: Finder) -> None:
    times = grid("XNYS", "2026-03-06", "2026-03-06", 2 * MINUTE)
    assert holes(find, [*times], "XNYS") == []
    assert len(holes(find, [*times], "XNYS", interval="1m")) == len(times) - 1


@pytest.mark.parametrize("interval", ["0s", "25h", "1"])
def test_lengths_that_make_no_sense(find: Finder, interval: str) -> None:
    with pytest.raises(ConfigError, match="interval"):
        holes(find, [0], "XNYS", interval=interval)


def test_bars_further_apart_than_a_day_count_as_daily(find: Finder) -> None:
    weekly = [at("2026-03-02"), at("2026-03-09"), at("2026-03-16")]
    assert [count for _, count in holes(find, [*weekly], "XNYS")] == [4, 4]


# ---------------------------------------------------------------- odd input


def test_symbols_start_and_end_on_their_own(find: Finder) -> None:
    times = grid("XNYS", "2026-03-06", "2026-03-06", MINUTE)
    data = pl.concat(
        [
            bars([*times[:5]], "A" * 5),
            bars([times[2]], "B"),
            bars([times[4], times[7]], "CC"),
            bars([times[9]]).with_columns(symbol=pl.lit(None, pl.String)),
        ]
    )
    found = find("missing_bars", data, kind="bars", sessions="XNYS")
    assert [(v["symbol"], v["ts_ns"], v["missing"]) for v in found] == [("C", times[5], 2)]


def test_order_copies_and_bars_outside_the_session_change_nothing(find: Finder) -> None:
    times = grid("XNYS", "2026-03-06", "2026-03-09", MINUTE)
    kept = without(times, times[100])
    odd = [times[0] - MINUTE, times[389] + MINUTE, at("2026-03-08T15:00"), None]
    assert holes(find, [*reversed(kept), *kept[50:60], *odd], "XNYS") == [(times[100], 1)]


@pytest.mark.parametrize("broken", [0, 1_772_807_400_000, -(2**63), 2**63 - 1])
def test_one_broken_time_costs_nothing(find: Finder, broken: int) -> None:
    times = grid("XNYS", "2026-03-06", "2026-03-09", MINUTE)
    kept = [*without(times, times[100]), broken]
    assert holes(find, kept, "XNYS") == [(times[100], 1)]


def test_a_broken_time_on_an_open_market_is_one_finding(find: Finder) -> None:
    times = grid("24/7", "2026-03-06", "2026-03-06", MINUTE)
    ((first, missing),) = holes(find, [0, *times], "24/7")
    assert first == MINUTE
    assert missing == times[0] // MINUTE - 1


def test_what_a_finding_says(find: Finder) -> None:
    times = grid("XNYS", "2026-03-06", "2026-03-06", MINUTE)
    describe = get_check("missing_bars").describe
    one, two = find(
        "missing_bars",
        bars([times[0], times[2], times[5]]),
        kind="bars",
        sessions="XNYS",
        interval="1m",
    )
    assert [describe(one), describe(two)] == [
        "1 bar of 1m is missing, the next is at 2026-03-06T14:32:00.000000000Z",
        "2 bars of 1m are missing, the next is at 2026-03-06T14:35:00.000000000Z",
    ]


def test_it_needs_sessions(find: Finder) -> None:
    with pytest.raises(ConfigError, match="24/7"):
        holes(find, [0], None)


# ---------------------------------------------------------------- scores


@pytest.mark.parametrize("backend", ["polars", "duckdb"])
@pytest.mark.parametrize("step", [MINUTE, HOUR, DAY], ids=["minutes", "hours", "days"])
@pytest.mark.parametrize("calendar", ["XNYS", "XLON", "24/7"])
def test_perfect_scores_for_bars_of_every_length(
    tmp_path: Path, calendar: str, step: int, backend: Backend
) -> None:
    """The generator only makes bars of one minute, so these come from the calendar itself."""
    rng = random.Random(step)
    times = grid(calendar, "2026-02-20", "2026-04-20" if step == MINUTE else "2026-12-24", step)
    frames, labels = [], []
    for symbol in ("A", "B"):
        gone: set[int] = set()
        for part in range(8):  # Holes that don't touch: each in its own eighth
            size = len(times) // 8
            start = part * size + rng.randrange(1, size // 2)
            hole = times[start : start + rng.choice([1, 2, size // 3])]
            gone.update(hole)
            labels.append(Label(row=None, symbol=symbol, ts_ns=hole[0]))
        kept = [time for time in times if time not in gone]
        frames.append(bars([*kept], symbol * len(kept)))
    data = pl.concat(frames)
    config = {"kind": "bars", "ts_unit": "ns", "sessions": calendar}
    report = tickcheck.run(data, {**config, "checks": {"missing_bars": None}}, backend=backend)
    truth = Labels(kind="bars", rows=data.height, seed=0, checks={"missing_bars": tuple(labels)})
    files = [tmp_path / "report.json", tmp_path / "labels.json"]
    for file, content in zip(files, (report, truth), strict=True):
        file.write_text(content.model_dump_json())
    done = subprocess.run(
        [sys.executable, str(SCORE), *map(str, files)], capture_output=True, text=True, check=False
    )
    assert "precision=1.000 recall=1.000  16 reported, 16 real" in done.stdout, done.stderr
    assert done.returncode == 0
