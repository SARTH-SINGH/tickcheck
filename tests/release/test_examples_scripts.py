"""The two example scripts, run against a local server instead of the real ones."""

import gzip
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from local_server import EXAMPLES, Server, answer, load, serving

import tickcheck
from tickcheck.checks import registry
from tickcheck.model import Kind
from tickcheck.synth.base import generate

TRADES = """exchange,symbol,timestamp,local_timestamp,id,side,price,amount
coinbase,BTC-USD,1796083200000000,1796083200100000,1,buy,47000.5,0.25
coinbase,BTC-USD,1796083201000000,1796083201100000,2,sell,0,0.5
"""
QUOTES = """exchange,symbol,timestamp,local_timestamp,ask_amount,ask_price,bid_price,bid_amount
coinbase,BTC-USD,1796083200000000,1796083200100000,1.5,47001,47000,2
coinbase,BTC-USD,1796083201000000,1796083201100000,1.5,47002,47000,0
"""
KINDS = ("trades", "quotes", "bars")
TARDIS_ARGS = ["--exchange", "coinbase", "--symbol", "BTC-USD", "--date", "2026-12-01"]
# 2026-12-01T00:00:00Z and the minute after it, newest first as the service sends them.
CANDLES = [[1796083260, 90, 120, 100, 110, 2.5], [1796083200, 95, 105, 100, 100, 1.5]]
CANDLE_ARGS = ["--product", "BTC-USD", "--end", "2026-12-02", "--days", "1"]


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    yield from serving(monkeypatch)


@pytest.fixture
def tardis(server: Server, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Server:
    monkeypatch.setattr(load("tardis_sample"), "BASE", server.url)
    monkeypatch.setenv("TICKCHECK_CACHE", str(tmp_path / "cache"))
    return server


@pytest.fixture
def coinbase(server: Server, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Server:
    script = load("coinbase_candles")
    monkeypatch.setattr(script, "BASE", server.url)
    monkeypatch.setattr(script, "PAUSE", 0)
    monkeypatch.setenv("TICKCHECK_CACHE", str(tmp_path / "cache"))
    return server


@pytest.mark.parametrize(
    ("kind", "body", "found"),
    [("trades", TRADES, "price is 0.0"), ("quotes", QUOTES, "bid_size is 0.0")],
)
def test_tardis_sample(
    tardis: Server,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    kind: str,
    body: str,
    found: str,
) -> None:
    path = f"/coinbase/{kind}/2026/12/01/BTC-USD.csv.gz"
    tardis.answers[path] = answer(gzip.compress(body.encode()))
    out = tmp_path / "report.html"

    code = load("tardis_sample").main([*TARDIS_ARGS, "--kind", kind, "--out", str(out)])

    assert code == 0
    assert found in capsys.readouterr().out
    assert found in out.read_text(encoding="utf-8")


def test_coinbase_candles(
    coinbase: Server, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    coinbase.answers["/products/BTC-USD/candles"] = answer(json.dumps(CANDLES).encode())
    out = tmp_path / "report.html"

    code = load("coinbase_candles").main([*CANDLE_ARGS, "--out", str(out)])

    assert code == 0
    assert out.exists()
    # One day of one-minute candles is 1440, asked for in five pages of 300.
    assert len(coinbase.requests) == 5
    # Every page gave the same two candles, which count once.
    assert "2 rows" in capsys.readouterr().out


def test_the_columns_of_a_candle_are_not_mixed_up() -> None:
    frame = load("coinbase_candles").to_frame("BTC-USD", [[60, 1.0, 4.0, 2.0, 3.0, 5.0]])

    assert frame.row(0, named=True) == {
        "ts": 60,
        "symbol": "BTC-USD",
        "open": 2.0,
        "high": 4.0,
        "low": 1.0,
        "close": 3.0,
        "volume": 5.0,
    }


def missing() -> object:
    return answer(b"", 404)


def cut_off() -> object:
    return answer(b"[[17960", length=500)


def not_200() -> object:
    return answer(b"slow down", 429)


@pytest.mark.parametrize(
    ("respond", "reason"),
    [(missing, "answered 404"), (cut_off, "cut off"), (not_200, "answered 429")],
)
@pytest.mark.usefixtures("tardis")
def test_a_download_that_fails_is_reported(
    coinbase: Server,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    respond: object,
    reason: str,
) -> None:
    for script, path, args in (
        ("tardis_sample", "/coinbase/trades/2026/12/01/BTC-USD.csv.gz", TARDIS_ARGS),
        ("coinbase_candles", "/products/BTC-USD/candles", CANDLE_ARGS),
    ):
        coinbase.answers[path] = respond()  # type: ignore[operator]
        code = load(script).main([*args, "--out", str(tmp_path / "report.html")])

        assert code == 2
        assert reason in capsys.readouterr().err
    assert not (tmp_path / "report.html").exists()
    assert not [path for path in (tmp_path / "cache").rglob("*") if path.is_file()]


def test_an_answer_that_is_not_candles(
    coinbase: Server, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    coinbase.answers["/products/BTC-USD/candles"] = answer(b'{"message": "maintenance"}')

    assert load("coinbase_candles").main(CANDLE_ARGS) == 2

    assert "not a list of candles" in capsys.readouterr().err
    assert not [path for path in (tmp_path / "cache").rglob("*") if path.is_file()]


@pytest.mark.parametrize(
    ("script", "args", "reason"),
    [
        ("tardis_sample", ["--date", "2026-12-02"], "first day of a month"),
        ("tardis_sample", ["--symbol", "../../secrets"], "not a name"),
        ("coinbase_candles", ["--end", "2100-01-01"], "not over yet"),
        ("coinbase_candles", ["--days", "0"], "at least 1"),
        ("coinbase_candles", ["--product", "a/b"], "not a name"),
    ],
)
def test_an_argument_that_cannot_work(
    script: str, args: list[str], reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        load(script).main(args)

    assert stopped.value.code == 2
    assert reason in capsys.readouterr().err


@pytest.mark.parametrize("kind", KINDS)
def test_an_example_config_runs_every_check_for_its_kind(kind: str) -> None:
    config = tickcheck.load_config(EXAMPLES / f"{kind}_checks.yaml")

    assert config.kind == kind
    # Not those of plugins, which someone may have installed.
    ours = {
        name
        for name, check in registry().items()
        if type(check).__module__.startswith("tickcheck.") and kind in check.kinds
    }
    assert set(config.checks) == ours
    # They name tickcheck's own columns, so they also fit data that `tickcheck.synth` makes.
    assert not config.columns


@pytest.mark.parametrize("kind", KINDS)
def test_an_example_config_fits_generated_data(kind: Kind) -> None:
    config = EXAMPLES / f"{kind}_checks.yaml"
    clean, _ = generate(kind, 20_000, 3, ())
    broken, labels = generate(kind, 20_000, 3, "all")

    assert tickcheck.run(clean, config).summary.violations == 0
    found = {r.check: r.violations for r in tickcheck.run(broken, config).results}
    assert found == {name: len(labels.checks.get(name, ())) for name in found}


@pytest.mark.parametrize(
    ("fixture", "script", "path", "body", "args"),
    [
        (
            "tardis",
            "tardis_sample",
            "/coinbase/trades/2026/12/01/BTC-USD.csv.gz",
            gzip.compress(TRADES.encode()),
            TARDIS_ARGS,
        ),
        (
            "coinbase",
            "coinbase_candles",
            "/products/BTC-USD/candles",
            json.dumps(CANDLES).encode(),
            CANDLE_ARGS,
        ),
    ],
    ids=["tardis", "coinbase"],
)
def test_the_crypto_examples_take_the_market_to_be_open_all_the_time(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fixture: str,
    script: str,
    path: str,
    body: bytes,
    args: list[str],
) -> None:
    request.getfixturevalue(fixture).answers[path] = answer(body)

    assert load(script).main([*args, "--out", str(tmp_path / "report.html")]) == 0

    printed = capsys.readouterr().out
    assert "out_of_session" not in printed
    assert "monotonic_timestamps" in printed
    assert "ERROR" not in printed
