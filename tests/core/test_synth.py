"""Generated data is clean where it says so, and its labels are the truth."""

import ast
from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path

import duckdb
import exchange_calendars
import polars as pl
import pytest
from conftest import find_on_both

import tickcheck
from tickcheck.checks import registry
from tickcheck.checks.base import Context
from tickcheck.model import COLUMNS, KINDS, Kind
from tickcheck.report import MAX_SAMPLES
from tickcheck.synth import Label, Labels, base, generate
from tickcheck.synth.__main__ import main
from tickcheck.synth.clean import (
    MAX_BAR_MOVE,
    MAX_GAP_NS,
    MAX_TRADE_MOVE,
    MAX_TRADE_SPREADS,
    trading_hours,
)
from tickcheck.synth.inject_common import Nonpositive

SYNTH = Path(base.__file__).parent
ROWS = 60_000
NAMES = {
    "nonpositive_values",
    "monotonic_timestamps",
    "duplicate_rows",
    "sequence_gaps",
    "crossed_book",
    "locked_book",
    "stale_quotes",
    "outlier_prints",
    "out_of_session",
    "ohlc_consistency",
    "missing_bars",
    "price_jump",
    "timestamp_resolution",
}
PAIRS = [(name, kind) for name, check in registry().items() for kind in sorted(check.kinds)]


def violations(name: str, data: pl.DataFrame, kind: Kind) -> set[Label]:
    """What a check reports with its defaults, as labels."""
    check = registry()[name]
    without = Context(kind=kind, ts_unit="ns")
    needs_sessions = check.problem(check.Params.model_validate({}), without) is not None
    choices = ["XNYS"] if needs_sessions else ["XNYS", None]
    if name == "stale_quotes":  # Without sessions, every night is a gap.
        choices = ["XNYS"]
    found = [find_on_both(name, data, kind, sessions, {}).violations for sessions in choices]
    rows = found[0].select("row", "symbol", "ts_ns")
    assert all(rows.equals(other.select("row", "symbol", "ts_ns")) for other in found)
    return {Label(row=row, symbol=symbol, ts_ns=ts) for row, symbol, ts in rows.rows()}


@pytest.mark.parametrize(("name", "kind"), PAIRS)
def test_clean_data_has_no_violations(name: str, kind: Kind) -> None:
    data, labels = generate(kind, ROWS, seed=1)
    assert labels.checks == {}
    assert violations(name, data, kind) == set()


@pytest.mark.parametrize("seed", [1, 2])
@pytest.mark.parametrize(("name", "kind"), PAIRS)
def test_every_check_finds_exactly_the_labels(name: str, kind: Kind, seed: int) -> None:
    """All errors together, so a check also has to ignore the ones meant for others."""
    data, labels = generate(kind, ROWS, seed=seed, inject="all")
    assert violations(name, data, kind) == set(labels.checks.get(name, ()))


@pytest.mark.parametrize(("name", "kind"), PAIRS)
def test_every_check_has_an_injector(name: str, kind: Kind) -> None:
    _, labels = generate(kind, ROWS, inject="all")
    assert labels.checks[name]


@pytest.mark.parametrize("kind", KINDS)
def test_label_names_exist_and_fit_in_a_report(kind: Kind) -> None:
    _, labels = generate(kind, ROWS, inject="all")
    assert set(labels.checks) <= NAMES
    for name, found in labels.checks.items():
        assert 0 < len(found) <= base.MAX_LABELS, f"{name}: see the docstring of Injector"


def test_five_injectors_can_trip_the_same_check(monkeypatch: pytest.MonkeyPatch) -> None:
    class Negative(base.Injector):
        kinds = frozenset({"trades"})

        def __init__(self, number: int) -> None:
            self.name = f"negative_{number}"  # type: ignore[misc]

        def inject(
            self,
            data: pl.DataFrame,
            places: Sequence[int],
            tools: base.Tools,  # noqa: ARG002
        ) -> tuple[pl.DataFrame, base.Marks]:
            marks = {"nonpositive_values": places}
            return base.change(data, places, size=[-1.0] * len(places)), marks

    monkeypatch.setattr(base, "injectors", lambda: tuple(Negative(n) for n in range(5)))
    data, labels = generate("trades", ROWS, inject="all")
    assert len(labels.checks["nonpositive_values"]) == base.MAX_LABELS == MAX_SAMPLES
    config = {"kind": "trades", "checks": {"nonpositive_values": None}}
    [result] = tickcheck.run(data, config).results
    shown = {Label(row=s.row, symbol=s.symbol, ts_ns=s.ts_ns) for s in result.samples}
    assert shown == set(labels.checks["nonpositive_values"])


@pytest.mark.parametrize("rows", [60_000, 300_000])
@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_clean_data_stays_within_its_stated_limits(seed: int, rows: int) -> None:
    """Default limits of checks are chosen with these numbers. Seed 3 has a spread of 0."""
    trades, _ = generate("trades", rows, seed)
    bars, _ = generate("bars", rows, seed)
    with duckdb.connect() as con:
        con.register("trades", trades.with_row_index("row"))
        con.register("bars", bars.with_row_index("row"))
        moved, spread = con.execute("""
            WITH near AS (
                SELECT price, median(price) OVER past AS middle, mad(price) OVER past AS spread,
                    count(*) OVER past AS seen
                FROM trades WINDOW past AS (
                    PARTITION BY symbol ORDER BY row ROWS BETWEEN 50 PRECEDING AND 1 PRECEDING
                )
            )
            SELECT max(abs(price - middle) / middle),
                max(abs(price - middle) / (1.4826 * spread)) FILTER (spread > 0)
            FROM near WHERE seen >= 20
        """).fetchall()[0]
        assert 0 < spread <= MAX_TRADE_SPREADS
        assert 0 < moved <= MAX_TRADE_MOVE
        jump = con.execute("""
            SELECT max(abs(move)) FROM (
                SELECT ln(close / lag(close) OVER (PARTITION BY symbol ORDER BY row)) AS move
                FROM bars
            )
        """).fetchall()[0][0]
        assert 0 < jump <= MAX_BAR_MOVE


@pytest.mark.parametrize("kind", ["trades", "quotes", "book_l2"])
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_gaps_in_open_time_stay_within_the_stated_limit(kind: Kind, seed: int) -> None:
    data, _ = generate(kind, 300_000, seed)
    hours = pl.DataFrame(trading_hours(), schema=["opened", "closed"], orient="row")
    length = pl.col("closed") - pl.col("opened")
    hours = hours.with_columns(before=length.cum_sum() - length)
    times = data.select("symbol", at=pl.col("ts").to_physical()).join_asof(
        hours, left_on="at", right_on="opened", coalesce=False
    )
    assert (times["at"] < times["closed"]).all()
    open_time = pl.col("before") + pl.col("at") - pl.col("opened")
    longest = times.select(open_time.diff().over("symbol").max()).item()
    assert 2 * 10**9 < longest <= MAX_GAP_NS


@pytest.mark.parametrize("kind", KINDS)
def test_shape(kind: Kind) -> None:
    data, labels = generate(kind, ROWS, seed=5)
    assert data.schema == {"ts": pl.Datetime("ns", "UTC"), "symbol": pl.String, **COLUMNS[kind]}
    assert data.height == labels.rows == ROWS
    assert data["symbol"].n_unique() > 1
    assert data.null_count().sum_horizontal().item() == 0
    assert data["ts"].is_sorted()
    if kind != "bars":
        gaps = data.select(pl.col("ts").unique().sort().diff().drop_nulls())["ts"]
        assert gaps.n_unique() > ROWS // 50


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("rows", [1, 3, 250])
def test_small_tables(kind: Kind, rows: int) -> None:
    data, _ = generate(kind, rows)
    assert 0 < data.height <= max(rows, 10)


@pytest.mark.parametrize("kind", KINDS)
def test_same_seed_same_bytes(tmp_path: Path, kind: Kind) -> None:
    def files(name: str, seed: int) -> tuple[bytes, bytes]:
        out, labels = tmp_path / f"{name}.parquet", tmp_path / f"{name}.json"
        command = f"--kind {kind} --rows {ROWS} --inject all --seed {seed} --out {out}"
        assert main([*command.split(), "--labels", str(labels)]) == 0
        return out.read_bytes(), labels.read_bytes()

    first = files("a", 3)
    assert files("b", 3) == first
    assert files("c", 4)[0] != first[0]
    assert Labels.model_validate_json(first[1]).seed == 3


def test_trading_hours_match_the_real_calendar() -> None:
    calendar = exchange_calendars.get_calendar("XNYS", start="2026-03-02", end="2026-12-31")
    real = [
        (int(row.open.timestamp()) * 10**9, int(row.close.timestamp()) * 10**9)
        for row in calendar.schedule.itertuples()
    ]
    assert list(trading_hours()) == real


def test_synth_shares_no_code_with_what_it_measures() -> None:
    allowed = ("tickcheck.model", "tickcheck.synth")
    for path in SYNTH.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom):
                assert node.level == 0, f"{path.name}: write imports in full"
                names = [node.module or ""]
                if node.module == "tickcheck":
                    names = [f"tickcheck.{alias.name}" for alias in node.names]
            for name in names:
                if name.split(".")[0] in ("tickcheck", "exchange_calendars"):
                    assert name.startswith(allowed), f"{path.name} imports {name}"


# ---------------------------------------------------------------- the framework


class Wild(base.Injector):
    """Adds a row, drops rows and marks something absent."""

    name = "wild"
    kinds = frozenset({"trades"})
    reach = 300

    def inject(
        self, data: pl.DataFrame, places: Sequence[int], tools: base.Tools
    ) -> tuple[pl.DataFrame, base.Marks]:
        copies = base.rows_at(data, places).with_columns(
            uid=pl.Series(tools.new_uids(len(places))), size=pl.lit(777.0)
        )
        data = base.insert_after(data, places, copies)
        gone = [uid for place in places for uid in base.run_from(data, place, 300)[2:]]
        marks = {"added": copies["uid"].to_list(), "absent": [base.Absent("SYM00", 5)]}
        return base.remove(data, gone), marks


FIXED: tuple[base.Injector, ...] = (Nonpositive(), Wild())
"""Not every injector there is: the tests below count rows and places, and new ones may come."""


def test_rows_that_injectors_add_and_drop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base, "injectors", lambda: FIXED)
    data, labels = generate("trades", ROWS, inject="all", places=4)
    assert data.height == labels.rows == ROWS + 4 - 4 * 298
    assert labels.checks["absent"] == (Label(row=None, symbol="SYM00", ts_ns=5),)
    added = [label.row for label in labels.checks["added"]]
    assert added == data.with_row_index().filter(pl.col("size") == 777)["index"].to_list()
    for row in added:
        assert row is not None
        before, new = data.row(row - 1, named=True), data.row(row, named=True)
        assert {**before, "size": 777.0} == new
    for label in labels.checks["nonpositive_values"]:
        assert label.row is not None
        found = data.row(label.row, named=True)
        assert min(found["price"], found["size"]) <= 0


def test_places_keep_their_distance() -> None:
    data, _ = generate("trades", ROWS)
    data = data.with_columns(uid=pl.int_range(pl.len(), dtype=pl.Int64))
    rng = base.np.random.default_rng(0)
    # Nearly as many as fit, so that nothing is far apart by luck.
    reserved = base._reserve(data, "trades", FIXED, 50, rng)
    order = data.with_columns(
        at=pl.int_range(pl.len()).over("symbol"), last=pl.len().over("symbol")
    )
    spans = []
    for injector in FIXED:
        assert len(set(reserved[injector.name])) == 50
        for row in base.rows_at(order, reserved[injector.name]).iter_rows(named=True):
            assert row["at"] >= 200
            assert row["at"] + injector.reach + 200 <= row["last"]
            spans.append((row["symbol"], row["at"], row["at"] + injector.reach))
    spans.sort()
    for (symbol, _, end), (other, start, _) in pairwise(spans):
        assert symbol != other or start - end >= 199


def test_mistakes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(ValueError, match="too few"):
        generate("trades", 500, inject="all")
    with pytest.raises(ValueError, match="'nope'"):
        generate("trades", ROWS, inject=["nope"])
    with pytest.raises(ValueError, match="at least 1"):
        generate("trades", 0)
    out = str(tmp_path / "x.parquet")
    assert main(["--kind", "bars", "--inject", "nope", "--out", out]) == 2
    assert "nope" in capsys.readouterr().err
