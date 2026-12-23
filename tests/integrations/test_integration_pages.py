"""The pages about other tools show code that works, and tickcheck doesn't need those tools."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
PAGES = sorted((ROOT / "docs" / "integrations").glob("*.md"))
TOOLS = ("dagster", "pandera")


def python(folder: Path, program: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", program],
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_each_tool_has_a_page() -> None:
    assert tuple(page.stem for page in PAGES) == TOOLS


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.stem)
def test_the_programs_shown_run(page: Path, tmp_path: Path) -> None:
    pytest.importorskip(page.stem)
    text = page.read_text(encoding="utf-8")
    programs = re.findall(r"^```python\n(.*?)^```\n(?:\n```text\n(.*?)^```$)?", text, re.M | re.S)
    assert programs
    for program, shown in programs:
        done = python(tmp_path, program)

        assert done.returncode == 0, done.stderr
        assert done.stdout == shown


@pytest.mark.parametrize("tool", TOOLS)
def test_tickcheck_works_without_the_tool(tool: str, tmp_path: Path) -> None:
    # A None entry in sys.modules makes any import of that name fail, as if it weren't installed.
    done = python(
        tmp_path,
        f"""
import sys
sys.modules["{tool}"] = None
import tickcheck, tickcheck.cli, tickcheck.integrations
data, config = "data.csv", {{"kind": "trades", "checks": {{"nonpositive_values": None}}}}
open(data, "w").write("ts,symbol,price,size\\n2026-03-09,A,1,1\\n")
assert tickcheck.run(data, config).summary.ok
try:
    import tickcheck.integrations.{tool}
except ImportError as error:
    print(error)
""",
    )

    assert done.returncode == 0, done.stderr
    assert f"pip install 'tickcheck[{tool}]'" in done.stdout


def test_importing_tickcheck_loads_neither_tool(tmp_path: Path) -> None:
    done = python(tmp_path, "import sys, tickcheck.cli; print(*sys.modules, sep='\\n')")

    assert done.returncode == 0, done.stderr
    assert not set(TOOLS) & set(done.stdout.split())
