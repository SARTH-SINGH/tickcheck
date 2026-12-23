"""The scores on the docs page and in the README are what the checks score now."""

import importlib.util
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest

from tickcheck.checks import registry

ROOT = Path(__file__).parents[2]


def load() -> ModuleType:
    if "_scores" not in sys.modules:
        spec = importlib.util.spec_from_file_location("_scores", ROOT / "docs" / "_scores.py")
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules["_scores"] = module
        spec.loader.exec_module(module)
    return sys.modules["_scores"]


@pytest.fixture(scope="module")
def measured() -> list[object]:
    found: list[object] = load().measure()
    return found


@pytest.fixture
def copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, measured: list[object]) -> Path:
    """The two files in a folder of their own, with the measuring already done."""
    (tmp_path / "docs").mkdir()
    shutil.copy(ROOT / "docs" / "scores.md", tmp_path / "docs")
    shutil.copy(ROOT / "README.md", tmp_path)
    monkeypatch.setattr(load(), "measure", lambda: measured)
    return tmp_path


def test_the_scores_shown_are_the_scores_now(measured: list[object]) -> None:
    # Only the scores. How many errors went in may change without making a number here wrong, and
    # `--check` is what compares the whole of both files.
    scores = load()
    page = (ROOT / "docs" / "scores.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert scores.shown_on_page(page) == {
        (r.check, r.kind): (r.precision, r.recall) for r in measured
    }
    assert scores.shown_in_readme(readme) == scores.worst(measured)


def test_every_check_is_measured_on_every_kind_it_works_on(measured: list[object]) -> None:
    ours = {
        (name, kind)
        for name, check in registry().items()
        if type(check).__module__.startswith("tickcheck.")
        for kind in check.kinds
    }
    assert {(r.check, r.kind) for r in measured} == ours
    assert all(r.errors > 0 for r in measured)


def test_check_passes_on_the_files_as_written(copy: Path) -> None:
    assert load().main([], root=copy) == 0
    assert load().main(["--check"], root=copy) == 0


@pytest.mark.parametrize("name", ["docs/scores.md", "README.md"])
def test_check_fails_on_an_edited_number(
    copy: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    load().main([], root=copy)
    path = copy / name
    text = path.read_text(encoding="utf-8")
    assert "1.000 |" in text
    path.write_text(text.replace("1.000 |", "0.999 |", 1), encoding="utf-8")

    assert load().main(["--check"], root=copy) == 1

    assert name in capsys.readouterr().err
    assert "0.999" in path.read_text(encoding="utf-8")  # --check changes nothing


def test_a_score_that_dropped_is_written_as_it_is() -> None:
    scores = load()
    rows = [
        scores.Row("some_check", "bars", errors=4, findings=5, precision=0.8, recall=1.0),
        scores.Row("some_check", "trades", errors=4, findings=3, precision=1.0, recall=0.75),
    ]

    assert "| `some_check` | bars | 4 | 5 | 0.800 | 1.000 |" in scores.page(rows)
    assert scores.worst(rows) == {"some_check": (0.8, 0.75)}
    # Never rounded up to a perfect score.
    assert scores.number(0.99999) == "0.999"
