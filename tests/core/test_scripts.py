"""The scripts say so when something is wrong, not only when it is right."""

import importlib.util
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import tickcheck
from tickcheck.synth import Labels, generate

SCRIPTS = Path(__file__).parent.parent.parent / "scripts"
Main = Callable[[list[str]], int]


def load_module(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    monkey = pytest.MonkeyPatch()
    with monkey.context() as patch:
        patch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
    return module


def load(name: str) -> Main:
    main: Main = load_module(name).main
    return main


score, compare = load("score"), load("compare_reports")
verify = load_module("verify_phase1")


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    data, labels = generate("trades", 60_000, seed=3, inject=["nonpositive_values"], places=6)
    paths = {"labels": tmp_path / "labels.json"}
    paths["labels"].write_text(labels.model_dump_json())
    config = {"kind": "trades", "checks": {"nonpositive_values": None}}
    for backend in ("polars", "duckdb"):
        paths[backend] = tmp_path / f"{backend}.json"
        report = tickcheck.run(data, config, backend=backend)  # type: ignore[arg-type]
        paths[backend].write_text(report.model_dump_json())
    return paths


def edit(path: Path, change: Callable[[Any], None]) -> str:
    value = json.loads(path.read_text())
    change(value)
    copy = path.with_name(f"edited-{path.name}")
    copy.write_text(json.dumps(value))
    return str(copy)


def test_a_perfect_score(files: dict[str, Path], capsys: pytest.CaptureFixture[str]) -> None:
    assert score([str(files["polars"]), str(files["labels"])]) == 0
    out = capsys.readouterr().out
    assert "nonpositive_values      precision=1.000 recall=1.000" in out


def test_a_missing_label_lowers_precision(
    files: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    labels = edit(files["labels"], lambda v: v["checks"]["nonpositive_values"].pop())
    assert score([str(files["polars"]), labels]) == 1
    assert "precision=0.833 recall=1.000" in capsys.readouterr().out


def test_a_missed_error_lowers_recall(
    files: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    def forget(report: Any) -> None:
        report["results"][0]["samples"].pop()
        report["results"][0]["violations"] -= 1

    assert score([edit(files["polars"], forget), str(files["labels"])]) == 1
    assert "precision=1.000 recall=0.833" in capsys.readouterr().out


def test_violations_that_are_not_shown_count_as_wrong(
    files: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    def more(report: Any) -> None:
        report["results"][0]["violations"] = 600

    assert score([edit(files["polars"], more), str(files["labels"])]) == 1
    out = capsys.readouterr().out
    assert "precision=0.010" in out
    assert "only 6 shown" in out


def test_a_broken_check_is_never_perfect(
    files: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(report: Any) -> None:
        report["results"][0] |= {"status": "error", "violations": 0, "samples": [], "error": "x"}

    empty = edit(files["labels"], lambda v: v["checks"].clear())
    assert score([edit(files["polars"], broken), empty]) == 1
    assert "error: x" in capsys.readouterr().out


def test_labels_of_other_data_are_refused(files: dict[str, Path]) -> None:
    other = edit(files["labels"], lambda v: v.update(rows=5))
    assert score([str(files["polars"]), other]) == 2
    assert score([str(files["polars"]), "nope.json"]) == 2
    assert score([]) == 2


def test_labels_go_through_json(files: dict[str, Path]) -> None:
    text = files["labels"].read_text()
    assert Labels.model_validate_json(text).model_dump_json() == text


def test_both_engines_are_identical(
    files: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    assert compare([str(files["polars"]), str(files["duckdb"])]) == 0
    assert capsys.readouterr().out == "identical\n"


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda r: r.update(rows=1), "rows: 60000 and 1"),
        (lambda r: r.update(rows=60_000.0), "rows: 60000 and 60000.0"),
        (lambda r: r.pop("kind"), 'kind: "trades" and nothing'),
        (lambda r: r.update(new=1), "new: nothing and 1"),
        (lambda r: r["results"][0]["samples"].pop(), "results[0].samples: "),
        (lambda r: r["results"][0]["samples"][1].update(row=0), "results[0].samples[1].row: "),
    ],
)
def test_any_difference_is_named(
    files: dict[str, Path],
    capsys: pytest.CaptureFixture[str],
    change: Callable[[Any], None],
    expected: str,
) -> None:
    assert compare([str(files["polars"]), edit(files["polars"], change)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("different\n")
    assert expected in out


def test_files_that_cannot_be_compared(files: dict[str, Path], tmp_path: Path) -> None:
    (tmp_path / "list.json").write_text("[]")
    assert compare([str(files["polars"]), "nope.json"]) == 2
    assert compare([str(files["polars"]), str(tmp_path / "list.json")]) == 2
    assert compare([]) == 2


@pytest.fixture
def with_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lets `python` and `tickcheck` be the ones that run this test."""
    here = str(Path(sys.executable).parent)
    monkeypatch.setenv("PATH", here + os.pathsep + os.environ["PATH"])


@pytest.mark.usefixtures("with_commands")
@pytest.mark.parametrize("kind", ["trades", "quotes", "bars"])
def test_verify_prints_pass_and_fail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    folder = tmp_path / "with a space"
    folder.mkdir()
    lines = verify.data_lines(kind, 60_000, folder, run="")
    assert verify.report(lines, SCRIPTS.parent)
    out = capsys.readouterr().out
    assert (out.count("PASS "), out.count("FAIL ")) == (5, 0)
    assert out.endswith("5 of 5 passed\n")

    labels = folder / f"{kind}_labels.json"
    truth = json.loads(labels.read_text())
    truth["checks"]["duplicate_rows"][0]["row"] += 1
    labels.write_text(json.dumps(truth))
    assert not verify.report(lines[1:], SCRIPTS.parent)
    out = capsys.readouterr().out
    assert (out.count("PASS "), out.count("FAIL ")) == (3, 1)
    assert "exit code 1, expected 0" in out
    assert "duplicate_rows          precision=0.750 recall=0.750" in out


@pytest.mark.usefixtures("with_commands")
def test_verify_looks_at_the_exit_code_and_at_the_text(tmp_path: Path) -> None:
    say = "python -c 'print(1); exit(3)'"
    assert verify.Line(say, code=3, prints=("1",)).problem(tmp_path) is None
    assert "exit code 3, expected 0" in verify.Line(say).problem(tmp_path)
    assert "didn't print '2'" in verify.Line(say, code=3, prints=("2",)).problem(tmp_path)
    assert not verify.report([], tmp_path)


def test_verify_never_works_in_a_folder_that_is_there(tmp_path: Path) -> None:
    with pytest.raises(FileExistsError):
        verify.main(["--work", str(tmp_path)])
    with pytest.raises(SystemExit):
        verify.main(["--only", "score.py"])
