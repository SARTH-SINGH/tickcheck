"""The docs site builds strictly, and a new check page needs no edit anywhere else."""

import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("mkdocs")
pytest.importorskip("material")

ROOT = Path(__file__).parents[2]

PAGE = """# temporary_check

## What it finds

Rows where `a | b` is wrong, as [the guide](../../guide/configuration.md) says. A second sentence
that the list leaves out.

## Definition

Nothing.
"""


def build(folder: Path) -> str:
    done = subprocess.run(
        [sys.executable, "-m", "mkdocs", "build", "--strict", "--site-dir", str(folder / "site")],
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return (folder / "site" / "checks" / "index.html").read_text(encoding="utf-8")


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    shutil.copy(ROOT / "mkdocs.yml", tmp_path)
    shutil.copytree(ROOT / "docs", tmp_path / "docs", ignore=shutil.ignore_patterns("__pycache__"))
    return tmp_path


def test_a_new_check_page_is_listed_and_in_the_menu(copy: Path) -> None:
    page = copy / "docs" / "checks" / "tick" / "temporary_check.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(PAGE, encoding="utf-8")

    listing = build(copy)

    table = listing[listing.index("<table") : listing.index("</table>")]
    assert 'href="tick/temporary_check/"' in table
    assert "temporary_check" in table
    assert "Rows where <code>a | b</code> is wrong, as the guide says." in table
    assert "second sentence" not in table
    home = (copy / "site" / "index.html").read_text(encoding="utf-8")
    assert 'href="checks/tick/temporary_check/"' in home


def test_the_listing_says_so_when_there_is_no_check_page() -> None:
    hook = runpy.run_path(str(ROOT / "docs" / "_hooks.py"))["on_page_markdown"]
    page = SimpleNamespace(file=SimpleNamespace(src_uri="checks/index.md"))
    files = SimpleNamespace(documentation_pages=lambda: [page.file])

    assert hook("# Checks", page=page, files=files) == "# Checks\n\nNo check has a page yet.\n"


def test_the_hook_is_not_published(copy: Path) -> None:
    build(copy)

    assert not (copy / "site" / "_hooks.py").exists()
    assert not (copy / "site" / "_scores.py").exists()
    assert not list((copy / "site").rglob("*.pyc"))
