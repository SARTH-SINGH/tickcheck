"""Suggested configs work, and errors in the data hardly change their limits."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import polars as pl
import pytest
import yaml
from pydantic import Field
from typer.testing import CliRunner

import tickcheck
from tickcheck.checks import registry
from tickcheck.checks.base import Check, Context, Rows
from tickcheck.cli import app
from tickcheck.config import Config, load_config
from tickcheck.model import KINDS, ConfigError, DataError, Kind
from tickcheck.params import CheckParams, Duration
from tickcheck.profile import LIMITS, Suggestion, limit, suggest
from tickcheck.runner import open_polars
from tickcheck.synth import generate

ROWS = 60_000
SECOND = 10**9
MEASURED: list[tuple[str, Kind]] = [
    ("stale_quotes", "quotes"),
    ("outlier_prints", "trades"),
    ("price_jump", "bars"),
]


def values(check: str, data: pl.DataFrame, kind: Kind) -> pl.DataFrame:
    opened = open_polars(data, Config.model_validate({"kind": kind, "sessions": "XNYS"}))
    return LIMITS[check][1](opened.frame, opened.ctx, {}).collect()


def damaged(data: pl.DataFrame, kind: Kind) -> pl.DataFrame:
    """About 60 large errors: silences for quotes, and wrong prices for the others."""
    at = pl.int_range(pl.len())
    if kind == "quotes":  # 12 silences in each of the 5 symbols
        return data.filter(at % 5000 > 100)
    column = "price" if kind == "trades" else "close"
    wrong = pl.col(column) * pl.when(at % 2000 == 500).then(10).otherwise(0.01)
    return data.with_columns(pl.when(at % 1000 == 500).then(wrong).otherwise(column).alias(column))


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize(("check", "kind"), MEASURED)
def test_errors_change_the_suggested_limits_by_less_than_10_percent(
    check: str, kind: Kind, seed: int
) -> None:
    clean = values(check, generate(kind, ROWS, seed)[0], kind)
    expected = limit(clean.lazy())
    assert expected is not None
    injected = values(check, generate(kind, ROWS, seed, inject="all")[0], kind)
    assert limit(injected.lazy()) == pytest.approx(expected, rel=0.1)
    bad = values(check, damaged(generate(kind, ROWS, seed)[0], kind), kind)
    assert limit(bad.lazy()) == pytest.approx(expected, rel=0.1)
    # The errors are large enough that a limit from the maximum would be useless.
    assert bad["value"].max() > 2 * clean["value"].max()  # type: ignore[operator]


@pytest.mark.parametrize("rows", [ROWS, 300_000])
@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
@pytest.mark.parametrize(("check", "kind"), MEASURED)
def test_clean_data_stays_below_its_suggested_limits(
    check: str, kind: Kind, seed: int, rows: int
) -> None:
    found = values(check, generate(kind, rows, seed)[0], kind)
    suggested = limit(found.lazy())
    assert suggested is not None
    assert suggested > found["value"].max()  # type: ignore[operator]


@pytest.mark.parametrize("inject", ["all", ()])
@pytest.mark.parametrize("kind", KINDS)
def test_run_accepts_every_suggestion(tmp_path: Path, kind: Kind, inject: Any) -> None:
    data, _ = generate(kind, ROWS, seed=2, inject=inject)
    suggestion = suggest(data, {"kind": kind, "sessions": "XNYS"})
    path = tmp_path / "c.yaml"
    path.write_text(suggestion.to_yaml(), encoding="utf-8")
    assert load_config(path) == suggestion.config
    # Every check for this kind is either suggested or left out with a reason.
    fitting = {name for name, check in registry().items() if kind in check.kinds}
    assert {*suggestion.config.checks, *suggestion.left_out} == fitting
    report = tickcheck.run(data, path)
    assert not {r.status for r in report.results} & {"error", "skipped"}
    if not inject:
        assert {r.status for r in report.results} == {"pass"}


class JumpParams(CheckParams):
    threshold: float = Field(default=0.2, description="The largest move.")


class StaleParams(CheckParams):
    max_gap: Duration = Field(default=5 * SECOND, description="The longest gap.")


class Fake(Check[Any]):
    """Finds the first `count` rows, or breaks when that is negative."""

    kinds = frozenset({"quotes", "bars"})

    def __init__(self, name: str, params: type[CheckParams], count: int = 0) -> None:
        self.name = name  # type: ignore[misc]
        self.Params = params
        self.count = count

    def lookback(self, _: Any) -> Rows:
        return Rows(1)

    def problem(self, _: Any, ctx: Context) -> str | None:
        return "needs sessions" if self.name == "open" and ctx.sessions is None else None

    def polars(self, data: pl.LazyFrame, _: Any, __: Context) -> pl.LazyFrame:
        if self.count < 0:
            raise RuntimeError("broken\non the way")
        return data.head(self.count).select("row", "symbol", "ts_ns")

    def duckdb(self, *_: Any) -> Any:
        raise NotImplementedError

    def describe(self, _: Mapping[str, Any]) -> str:
        return "found"


def suggest_with(
    monkeypatch: pytest.MonkeyPatch, data: pl.DataFrame, kind: Kind, *checks: Fake
) -> Suggestion:
    monkeypatch.setattr("tickcheck.profile.registry", lambda: {c.name: c for c in checks})
    return suggest(data, {"kind": kind})


def test_limits_severities_and_reasons(monkeypatch: pytest.MonkeyPatch) -> None:
    data, _ = generate("bars", 5000)
    got = suggest_with(
        monkeypatch,
        data,
        "bars",
        Fake("price_jump", JumpParams, count=1),
        Fake("common", CheckParams, count=51),
        Fake("rare", CheckParams, count=50),
        Fake("open", CheckParams),
        Fake("breaks", CheckParams, count=-1),
    )
    text = got.to_yaml()
    checks = yaml.safe_load(text)["checks"]
    assert 0.003 < checks["price_jump"]["params"]["threshold"] < 0.005
    assert checks["common"] == {"severity": "warn"}
    assert checks["rare"] is None
    assert got.left_out["open"] == "needs sessions"
    assert "  # threshold is 5 times the usual high values of this data\n" in text
    assert "  # Finds 1 violation in 5,000 rows\n  price_jump:\n" in text
    assert "51 violations in 5,000 rows. That is common here, so it only warns" in text
    assert "#   breaks: could not finish: RuntimeError: broken\\non the way\n" in text


def test_lengths_of_time_are_written_as_such(monkeypatch: pytest.MonkeyPatch) -> None:
    data, _ = generate("quotes", 5000)
    got = suggest_with(monkeypatch, data, "quotes", Fake("stale_quotes", StaleParams))
    written = yaml.safe_load(got.to_yaml())["checks"]["stale_quotes"]["params"]["max_gap"]
    assert written.endswith("ms")
    assert 5000 < int(written[:-2]) < 15_000


@pytest.mark.parametrize("rows", [0, 999])
def test_too_little_data_keeps_the_default(monkeypatch: pytest.MonkeyPatch, rows: int) -> None:
    data = generate("bars", 5000)[0].head(rows)
    if rows == 0:
        with pytest.raises(DataError, match="no check"):
            suggest(data, {"kind": "bars"})
        return
    got = suggest_with(monkeypatch, data, "bars", Fake("price_jump", JumpParams))
    assert got.config.checks["price_jump"].params == {}
    assert "The data doesn't show what threshold should be. It's a default" in got.to_yaml()


def test_a_price_that_never_moves_keeps_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    data = generate("bars", 5000)[0].with_columns(close=1.0)
    got = suggest_with(monkeypatch, data, "bars", Fake("price_jump", JumpParams))
    assert got.config.checks["price_jump"].params == {}


@pytest.mark.parametrize("kind", ["trades", "quotes", "bars"])
@pytest.mark.parametrize(
    ("unit", "size"), [("ns", 1), ("us", 10**3), ("ms", 10**6), ("s", 10**9), (None, None)]
)
def test_the_kind_and_the_time_unit_are_found(
    tmp_path: Path, kind: Kind, unit: str | None, size: int | None
) -> None:
    data, _ = generate(kind, 2000)
    if size is not None:
        data = data.with_columns(pl.col("ts").to_physical() // size)
    path = tmp_path / "d.parquet"
    data.write_parquet(path)
    csv = tmp_path / "d.csv"
    data.write_csv(csv)
    for source in (data, data.lazy(), path, [csv]):
        config = suggest(source).config  # type: ignore[arg-type]
        assert (config.kind, config.ts_unit) == (kind, unit)
        assert tickcheck.run(source, config).rows == data.height  # type: ignore[arg-type]


def test_what_can_not_be_found_is_asked_for() -> None:
    book, _ = generate("book_l2", 100)
    with pytest.raises(ConfigError, match="trades or book_l2"):
        suggest(book)
    with pytest.raises(ConfigError, match="no kind of data has these columns: a, b"):
        suggest(pl.DataFrame({"a": [1], "b": [2]}))
    trades = pl.DataFrame({"ts": [5], "symbol": ["A"], "price": [1.0], "size": [1.0]})
    with pytest.raises(DataError, match="Set ts_unit"):  # 5 is no plausible time in any unit.
        suggest(trades)


def test_what_is_known_is_kept() -> None:
    data = generate("trades", 2000)[0].rename({"price": "px"})
    known = {"columns": {"price": "px"}, "sessions": "XNYS", "checks": {"nonpositive_values": {}}}
    config = suggest(data, known).config
    assert (config.kind, config.columns) == ("trades", {"price": "px"})
    assert yaml.safe_load(suggest(data, known).to_yaml())["sessions"] == {"calendar": "XNYS"}
    assert suggest(data, config).config == config


def test_the_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    generate("trades", 5000, inject="all", places=1)[0].write_parquet("t.parquet")
    Path("known.yaml").write_text("kind: trades\nsessions: XTKS\n")
    done = CliRunner().invoke(app, ["profile", "t.parquet", "--sessions", "XNYS"])
    assert (done.exit_code, done.stderr) == (0, "")
    assert done.stdout == suggest("t.parquet", {"sessions": "XNYS"}).to_yaml()
    done = CliRunner().invoke(app, ["profile", "t.parquet", "-c", "known.yaml"])
    assert yaml.safe_load(done.stdout)["sessions"] == {"calendar": "XTKS"}
    done = CliRunner().invoke(app, ["profile", "t.parquet", "--kind", "bars"])
    assert done.exit_code == 2
    assert "missing 'open'" in done.stderr
