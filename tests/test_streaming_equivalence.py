"""Data in chunks gives exactly the report that the same data gives in one piece.

Like the parity tests, the general ones name no check, so a new one is covered from the start.
"""

import random
from collections.abc import Iterator
from datetime import date, timedelta
from itertools import pairwise, product
from typing import Any

import polars as pl
import pytest
from conftest import FRIDAY_OPEN, MESSY, SECOND, Fixtures
from hypothesis import given, settings
from hypothesis import strategies as st
from test_parity import PAIRS, session_choices, tables, variants

import tickcheck
from tickcheck.checks import registry
from tickcheck.checks.base import AnyCheck, Context, Keys, Rows
from tickcheck.model import KINDS, Backend, ConfigError, DataError, Kind, format_ts
from tickcheck.sessions import SessionTable
from tickcheck.streaming import Stream
from tickcheck.synth import generate

BACKENDS: tuple[Backend, ...] = ("polars", "duckdb")
MORE: dict[str, list[dict[str, Any]]] = {
    "duplicate_rows": [{"key": ["price"]}, {"key": ["volume"]}, {"key": ["bid", "ts"]}],
    "outlier_prints": [{"window": 5, "min_trades": 1}],
    "stale_quotes": [{"end": format_ts(FRIDAY_OPEN + 4 * 86_400 * SECOND)}],
    "timestamp_resolution": [{"expected_unit": "ms"}],
}
"""Parameters that change which earlier rows matter. Those that don't fit a kind are left out."""


def cut(frame: pl.DataFrame, size: int | str) -> Iterator[pl.DataFrame]:
    """Chunks of one size, or of random sizes, a few of them empty."""
    rng, at = random.Random(5), 0
    while at < frame.height:
        length = size if isinstance(size, int) else rng.choice([0, 1, 2, 30, 900, 4_000])
        yield frame.slice(at, length)
        at += length


def choices(check: AnyCheck, kind: Kind) -> list[dict[str, Any]]:
    found = variants(check)
    for params in MORE.get(check.name, []):
        planned = check.Params.model_validate(params)
        problem = check.problem(planned, Context(kind, "ns"))
        if problem is None or "sessions" in problem:
            found.append(params)
    return found


def config(kind: Kind, checks: dict[str, Any], sessions: Any = "XNYS") -> dict[str, Any]:
    return {"kind": kind, "ts_unit": "ns", "sessions": sessions, "checks": checks}


def in_chunks(chunks: Any, setup: dict[str, Any], backend: Backend = "polars") -> tickcheck.Report:
    stream = Stream(setup, backend=backend)
    for chunk in chunks:
        stream.add(chunk)
    return stream.report()


@pytest.fixture(scope="module")
def big() -> dict[Kind, pl.DataFrame]:
    """Every kind of data with every error the library can make in it."""
    return {kind: generate(kind, 25_000, 3, "all")[0] for kind in KINDS}


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("size", [1_000, 10_000, "random"])
@pytest.mark.parametrize(("name", "kind"), PAIRS)
def test_chunks_give_the_same_report_as_the_whole(
    name: str, kind: Kind, size: int | str, backend: Backend, big: dict[Kind, pl.DataFrame]
) -> None:
    check = registry()[name]
    for params in choices(check, kind):
        setup = config(kind, {name: {"params": params}})
        whole = tickcheck.run(big[kind], setup, backend=backend)
        assert whole.results[0].status != "error", whole.results[0].error
        assert in_chunks(cut(big[kind], size), setup, backend) == whole


@pytest.mark.parametrize("size", [1, 7, 100, "random"])
@pytest.mark.parametrize(
    ("kind", "fixture"), [(kind, name) for kind, name in MESSY if name != "minutes"]
)
def test_messy_data_in_small_chunks(
    kind: Kind, fixture: str, size: int | str, messy: Fixtures
) -> None:
    frame = messy(kind)[fixture]
    if isinstance(size, int):
        frame = frame.head(100 * size)
    for sessions in ("XNYS", None):
        checks = {
            name: None
            for name, check in registry().items()
            if kind in check.kinds and sessions in session_choices(check, kind)
        }
        setup = config(kind, checks, sessions)
        assert in_chunks(cut(frame, size), setup) == tickcheck.run(frame, setup)


@pytest.mark.parametrize(("name", "kind"), PAIRS)
@settings(max_examples=25, deadline=None)
@given(data=st.data())
def test_generated_data_cut_anywhere(name: str, kind: Kind, data: st.DataObject) -> None:
    check = registry()[name]
    params = data.draw(st.sampled_from(choices(check, kind)))
    sessions = data.draw(st.sampled_from(session_choices(check, kind)))
    if check.problem(check.Params.model_validate(params), _context(kind, sessions)) is not None:
        return
    frame = data.draw(tables(kind))
    cuts = data.draw(st.lists(st.integers(0, frame.height), max_size=6))
    chunks = [frame[a:b] for a, b in pairwise([0, *sorted(cuts), frame.height])]
    setup = config(kind, {name: {"params": params}}, sessions)
    try:
        whole = tickcheck.run(frame, setup)
    except ConfigError:
        with pytest.raises(ConfigError, match="stale_quotes: end"):
            in_chunks(chunks, setup)
        return
    assert in_chunks(chunks, setup) == whole


def _context(kind: Kind, sessions: str | None) -> Any:
    far = SessionTable.of([(0, 1)], -(2**63), 2**63 - 1)
    return Context(kind, "ns", far if sessions else None)


# ---------------------------------------------------------------- errors right on an edge


def trades(rows: int, **columns: Any) -> pl.DataFrame:
    base = {
        "ts": [FRIDAY_OPEN + at * SECOND for at in range(rows)],
        "symbol": ["A"] * rows,
        "price": [10.0 + at * 37 % 101 / 1_000 for at in range(rows)],
        "size": [1.0] * rows,
        "seq": list(range(rows)),
    }
    return pl.DataFrame({**base, **columns})


def edge_cases() -> dict[str, tuple[Kind, pl.DataFrame, dict[str, Any]]]:
    """For every check that looks back, an error that needs rows from before row 60."""
    gap = trades(100).with_columns(seq=pl.col("seq") + 5 * (pl.col("seq") >= 60).cast(pl.Int64))
    back = trades(100).with_columns(ts=pl.col("ts") - 30 * SECOND * (pl.col("seq") >= 60))
    spike = trades(100).with_columns(price=pl.col("price") + 5 * (pl.col("seq") == 60))
    twice = pl.concat([trades(60), trades(60).tail(1), trades(100).tail(40)])
    quotes = trades(100).select(
        pl.col("ts") + 900 * SECOND * (pl.col("seq") >= 60),
        "symbol",
        bid=9.0,
        ask=10.0,
        bid_size=1.0,
        ask_size=1.0,
    )
    book = pl.DataFrame(
        {
            "ts": [FRIDAY_OPEN + at // 4 * SECOND for at in range(2, 102)],
            "symbol": ["A"] * 100,
            "side": ["ask", "ask", "bid", "bid"] * 25,
            "price": [11.0, 12.0, 9.0, 8.0] * 25,
            "size": [1.0] * 100,
        }
    )
    bars = trades(100).select(
        pl.col("ts").sort() + 60 * SECOND * pl.col("seq"),
        "symbol",
        volume=1.0,
        open=10.0,
        high=30.0,
        low=1.0,
        close=10.0 + 10 * (pl.col("seq") >= 60),
    )
    at_60 = pl.int_range(pl.len()) == 60
    return {
        "sequence_gaps": ("trades", gap, {}),
        "monotonic_timestamps": ("trades", back, {}),
        "outlier_prints": ("trades", spike, {}),
        "duplicate_rows": ("trades", twice, {}),
        "stale_quotes": ("quotes", quotes, {}),
        "crossed_book": (
            "book_l2",
            book.with_columns(price=pl.when(at_60).then(8.5).otherwise("price")),
            {},
        ),
        "locked_book": (
            "book_l2",
            book.with_columns(price=pl.when(at_60).then(9.0).otherwise("price")),
            {},
        ),
        "price_jump": ("bars", bars, {}),
        "missing_bars": ("bars", pl.concat([bars.head(60), bars.tail(37)]), {}),
        "timestamp_resolution": ("trades", trades(100), {"expected_unit": "ms"}),
    }


EDGES = edge_cases()


def test_every_check_that_looks_back_has_an_edge_case() -> None:
    looks_back = {
        name
        for (name, check), more in product(registry().items(), [False, True])
        for params in [{}, *(MORE.get(name, []) if more else [])]
        if check.lookback(check.Params.model_validate(params)) != Rows(0)
    }
    assert looks_back == set(EDGES)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("name", EDGES)
def test_an_error_on_the_edge_of_a_chunk(name: str, backend: Backend) -> None:
    kind, frame, params = EDGES[name]
    setup = config(kind, {name: {"params": params}})
    whole = tickcheck.run(frame, setup, backend=backend)
    assert whole.results[0].violations == 1
    assert in_chunks([frame[:60], frame[60:]], setup, backend) == whole
    assert in_chunks(cut(frame, 1), setup, backend) == whole


@pytest.mark.parametrize("name", EDGES)
def test_a_lookback_that_is_too_small_is_noticed(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The test above can fail: with one row too few, or none, the report is another."""
    kind, frame, params = EDGES[name]
    check = registry()[name]
    setup = config(kind, {name: {"params": params}})
    whole = tickcheck.run(frame, setup)
    right = check.lookback(check.Params.model_validate(params))
    small = Rows(right.count - 1, right.by) if isinstance(right, Rows) else Rows(0)
    monkeypatch.setattr(type(check), "lookback", lambda *_: small)
    assert in_chunks(cut(frame, 1), setup) != whole


# ---------------------------------------------------------------- what the rest promises


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_report_after_every_chunk(backend: Backend, messy: Fixtures) -> None:
    """Also when later rows change what was found before, as in a snapshot cut in two."""
    frame = messy("book_l2")["messy"].head(800)
    checks = {name: None for name, check in registry().items() if "book_l2" in check.kinds}
    setup = config("book_l2", checks)
    stream, rows = Stream(setup, backend=backend), 0
    for chunk in cut(frame, 90):
        stream.add(chunk)
        rows += chunk.height
        assert stream.report() == tickcheck.run(frame.head(rows), setup, backend=backend)


def test_rows_without_a_time_repeat_across_chunks() -> None:
    """Their chunks have no time in common, and still belong together."""
    lost = trades(1).with_columns(ts=pl.lit(None, pl.Int64))
    frame = pl.concat([trades(10), lost, trades(20).tail(10), lost])
    setup = config("trades", {"duplicate_rows": None})
    whole = tickcheck.run(frame, setup)
    assert whole.results[0].violations == 1
    assert in_chunks([frame[:11], frame[11:]], setup) == whole


def test_nothing_yet() -> None:
    setup = config("trades", {"nonpositive_values": None, "timestamp_resolution": None})
    assert Stream(setup).report() == tickcheck.run(trades(0), setup)


def test_a_chunk_that_cannot_be_read_changes_nothing() -> None:
    setup = config("trades", {"sequence_gaps": None, "duplicate_rows": None})
    stream = Stream(setup)
    stream.add(trades(10))
    with pytest.raises(DataError, match="missing 'price'"):
        stream.add(trades(10).drop("price"))
    with pytest.raises(DataError, match="in us, but in ns in earlier chunks"):
        stream.add(trades(10).with_columns((pl.col("ts") // 1_000).cast(pl.Datetime("us"))))
    stream.add(trades(20).tail(10))
    assert stream.report() == tickcheck.run(trades(20), setup)


def test_mistakes_in_the_config_are_found_early() -> None:
    with pytest.raises(ConfigError, match="no checks"):
        Stream(config("trades", {}))
    with pytest.raises(ConfigError, match="no backend"):
        Stream(config("trades", {"sequence_gaps": None}), backend="spark")  # type: ignore[arg-type]
    stream = Stream(config("bars", {"missing_bars": None}, None))
    with pytest.raises(ConfigError, match="missing_bars: needs sessions"):
        stream.add(EDGES["missing_bars"][1])


@pytest.mark.parametrize("kind_of_error", [ValueError, ConfigError, DataError])
def test_a_check_that_breaks_does_not_stop_the_others(
    kind_of_error: type[Exception], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any) -> pl.LazyFrame:
        raise kind_of_error("broken on purpose")

    monkeypatch.setattr(type(registry()["sequence_gaps"]), "polars", broken)
    setup = config("trades", {"sequence_gaps": None, "duplicate_rows": None})
    frame = EDGES["duplicate_rows"][1]
    report = in_chunks(cut(frame, 25), setup)
    assert report == tickcheck.run(frame, setup)
    assert [result.status for result in report.results] == ["error", "fail"]


@pytest.mark.parametrize("kind_of_error", [ValueError, ConfigError])
@pytest.mark.parametrize("backend", BACKENDS)
def test_a_lookback_that_breaks_is_the_result_of_its_check(
    backend: Backend, kind_of_error: type[Exception], monkeypatch: pytest.MonkeyPatch
) -> None:
    """As with any other mistake in a check, such as one from a plugin."""

    def broken(*_: Any) -> Rows:
        raise kind_of_error("broken on purpose")

    monkeypatch.setattr(type(registry()["sequence_gaps"]), "lookback", broken)
    frame = EDGES["monotonic_timestamps"][1]
    setup = config("trades", {"sequence_gaps": None, "monotonic_timestamps": None})
    bad, good = in_chunks(cut(frame, 25), setup, backend).results
    assert (bad.status, bad.error) == ("error", f"{kind_of_error.__name__}: broken on purpose")
    alone = config("trades", {"monotonic_timestamps": None})
    assert (good,) == tickcheck.run(frame, alone, backend=backend).results
    assert good.status == "fail"
    nothing = Stream(setup, backend=backend).report().results
    assert [result.status for result in nothing] == ["error", "skipped"]


@pytest.mark.parametrize("wrong", [None, 1, Rows])
def test_a_lookback_of_another_type_says_so(wrong: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(type(registry()["sequence_gaps"]), "lookback", lambda *_: wrong)
    result = in_chunks([trades(5)], config("trades", {"sequence_gaps": None})).results[0]
    assert result.status == "error"
    assert "not Rows, Keys or Everything" in (result.error or "")


def test_a_finding_without_a_row_needs_the_whole_data(monkeypatch: pytest.MonkeyPatch) -> None:
    """In a chunk, nobody could tell whether it is new."""
    kind, frame, _ = EDGES["missing_bars"]
    monkeypatch.setattr(type(registry()["missing_bars"]), "lookback", lambda *_: Keys(("symbol",)))
    result = in_chunks([frame], config(kind, {"missing_bars": None})).results[0]
    assert result.status == "error"
    assert "Everything" in (result.error or "")


def test_what_is_kept_does_not_grow_without_need() -> None:
    """Checks that look back a fixed number of rows don't need the data that has passed."""
    stream = Stream(config("trades", {"monotonic_timestamps": None, "outlier_prints": None}))
    for chunk in cut(trades(5_000), 500):
        stream.add(chunk)
    assert stream.rows_kept == 1 + 50


@pytest.mark.parametrize("backend", BACKENDS)
def test_an_earlier_time_later_on_does_not_change_what_was_found(backend: Backend) -> None:
    """After a long break, the last session is far from the first times seen."""
    closed = [str(date(2026, 2, 1) + timedelta(days=at)) for at in range(60)]
    sessions = {"timezone": "UTC", "hours": ["09:00-17:00"], "holidays": closed}
    march = trades(3)
    january = march.with_columns(pl.col("ts") - 50 * 86_400 * SECOND)
    setup = config("trades", {"out_of_session": None}, sessions)
    whole = tickcheck.run(pl.concat([march, january]), setup, backend=backend)
    assert whole.results[0].violations == 3
    assert whole.results[0].samples[0].fields["close_ns"] is not None
    assert in_chunks([march, january], setup, backend) == whole
