"""The `tickcheck` command: what it prints, what it writes, and its exit codes."""

import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

import tickcheck
from tickcheck.checks import registry
from tickcheck.cli import app

HEADER = "ts,symbol,price,size\n"
FINE = HEADER + "2026-03-09T13:30:00Z,A,1.5,10\n"
BAD = HEADER + "2026-03-09T13:30:00Z,A,1.5,10\n2026-03-09T13:30:01Z,B,0,10\n"


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    Path("fine.csv").write_text(FINE)
    Path("bad.csv").write_text(BAD)
    Path("c.yaml").write_text("kind: trades\nchecks:\n  nonpositive_values:\n")
    Path("warn.toml").write_text(
        'kind = "trades"\n[checks.nonpositive_values]\nseverity = "warn"\n'
    )
    return tmp_path


def call(*arguments: str) -> Result:
    result = CliRunner().invoke(app, arguments)
    assert result.exception is None or isinstance(result.exception, SystemExit)
    return result


@pytest.mark.usefixtures("folder")
@pytest.mark.parametrize("backend", ["polars", "duckdb"])
def test_exit_codes_0_and_1(backend: str) -> None:
    fine = call("run", "--config", "c.yaml", "--backend", backend, "fine.csv")
    assert (fine.exit_code, fine.stderr) == (0, "")
    assert "pass     nonpositive_values  1 row\n" in fine.stdout
    assert fine.stdout.endswith("OK: 1 passed\n")
    bad = call("run", "-c", "c.yaml", "--backend", backend, "bad.csv")
    assert (bad.exit_code, bad.stderr) == (1, "")
    assert "FAIL     nonpositive_values  1 violation in 2 rows\n" in bad.stdout
    assert "row 1, B, 2026-03-09T13:30:01.000000000Z: price is 0.0\n" in bad.stdout
    assert bad.stdout.endswith("NOT OK: 1 failed\n")


@pytest.mark.usefixtures("folder")
def test_a_warning_alone_exits_with_0() -> None:
    result = call("run", "-c", "warn.toml", "bad.csv")
    assert result.exit_code == 0
    assert "1 violation in 2 rows, severity warn" in result.stdout


@pytest.mark.usefixtures("folder")
@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["-c", "nope.yaml", "fine.csv"], "nope.yaml"),
        (["-c", "c.yaml", "nope.csv"], "nope.csv"),
        (["-c", "c.yaml", "--backend", "spark", "fine.csv"], "spark"),
        (["-c", "c.yaml"], "data"),
        (["fine.csv"], "--config"),
        (["-c", "c.yaml", "fine.csv", "--json", "fine.csv/r.json"], "fine.csv/r.json"),
        (["-c", "c.yaml", "fine.csv", "--html", "fine.csv/r.html"], "fine.csv/r.html"),
    ],
)
def test_exit_code_2_for_everything_that_can_not_be_used(
    arguments: list[str], message: str
) -> None:
    result = call("run", *arguments)
    assert result.exit_code == 2
    assert message.lower() in result.stderr.lower()


@pytest.mark.usefixtures("folder")
def test_several_files_and_patterns_are_one_table() -> None:
    result = call("run", "-c", "c.yaml", "fine.csv", "bad.csv")
    assert result.exit_code == 1
    assert result.stdout.startswith("trades, 3 rows, 2 symbols, ")
    assert "row 2, B" in result.stdout
    assert "trades, 3 rows" in call("run", "-c", "c.yaml", "*.csv").stdout


@pytest.mark.usefixtures("folder")
def test_written_reports() -> None:
    result = call("run", "-c", "c.yaml", "bad.csv", "--json", "r.json", "--html", "r.html")
    assert result.exit_code == 1  # They are written although a check failed.
    report = tickcheck.run("bad.csv", "c.yaml")
    assert tickcheck.read_report("r.json") == report
    assert Path("r.html").read_text(encoding="utf-8") == report.to_html()
    assert result.stdout == report.to_text()


@pytest.mark.usefixtures("folder")
def test_written_reports_create_missing_folders() -> None:
    json_path = Path("reports/nested/r.json")
    html_path = Path("pages/nested/r.html")
    result = call(
        "run", "-c", "c.yaml", "fine.csv", "--json", str(json_path), "--html", str(html_path)
    )
    assert (result.exit_code, result.stderr) == (0, "")
    report = tickcheck.run("fine.csv", "c.yaml")
    assert tickcheck.read_report(json_path) == report
    assert html_path.read_text(encoding="utf-8") == report.to_html()


@pytest.mark.parametrize("name", registry())
def test_explain_prints_the_definition_and_every_default(name: str) -> None:
    check = registry()[name]
    result = call("explain", name)
    assert result.exit_code == 0
    definition = type(check).__doc__
    assert definition is not None
    words = " ".join(result.stdout.split())
    assert " ".join(definition.split()) in words
    for field, info in check.Params.model_fields.items():
        assert f"\n  {field}: " in result.stdout
        assert " ".join((info.description or "").split()) in words


def test_explain_shows_defaults_the_way_a_config_has_them() -> None:
    assert "\n  columns: null\n" in call("explain", "nonpositive_values").stdout


def test_explain_an_unknown_check() -> None:
    result = call("explain", "nonpositive_vals")
    assert (result.exit_code, result.stdout) == (2, "")
    assert "Did you mean 'nonpositive_values'" in result.stderr


def test_the_installed_command() -> None:
    command = Path(sys.executable).with_name("tickcheck")
    done = subprocess.run([command, "--version"], capture_output=True, text=True, check=False)
    assert (done.returncode, done.stdout.strip()) == (0, tickcheck.__version__)
