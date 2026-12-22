"""The code in the README and on the docs pages runs, and prints what they say it prints."""

import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

import tickcheck

DOCS = Path(__file__).parents[2] / "docs"
README = DOCS.parent / "README.md"
HOME = DOCS / "index.md"
CONFIGURATION = DOCS / "guide" / "configuration.md"


def blocks(page: Path, language: str) -> list[str]:
    text = page.read_text(encoding="utf-8")
    return re.findall(rf"^```{language}\n(.*?)^```$", text, re.MULTILINE | re.DOTALL)


def examples() -> list[object]:
    """Each program on a page, with the output block that follows it."""
    found = []
    for page in (README, HOME, CONFIGURATION):
        text = page.read_text(encoding="utf-8")
        pairs = re.findall(
            r"^```python\n(.*?)^```$(?:(?!^```).)*^```text\n(.*?)^```$", text, re.M | re.S
        )
        assert len(pairs) == len(blocks(page, "python")), f"{page.name}: a program shows no output"
        found += [
            pytest.param(page, program, shown, id=f"{page.stem}-{number}")
            for number, (program, shown) in enumerate(pairs, 1)
        ]
    return found


@pytest.mark.parametrize(("page", "program", "shown"), examples())
def test_the_output_shown_is_the_output(
    page: Path, program: str, shown: str, tmp_path: Path
) -> None:
    if page == HOME:
        (config,) = blocks(page, "yaml")
        (tmp_path / "checks.yaml").write_text(config, encoding="utf-8")

    done = subprocess.run(
        [sys.executable, "-c", program],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert done.returncode == 0, done.stderr
    assert done.stdout == shown


def test_every_config_shown_is_accepted() -> None:
    shown = [
        *(yaml.safe_load(block) for block in blocks(CONFIGURATION, "yaml")),
        *(tomllib.loads(block) for block in blocks(CONFIGURATION, "toml")),
    ]
    whole = [config for config in shown if "kind" in config]
    assert len(whole) >= 3
    for config in whole:
        tickcheck.load_config(config)
    # The rest are parts of one, shown on their own.
    for part in shown:
        if "kind" not in part:
            tickcheck.load_config({"kind": "trades", **part})


def test_the_readme_links_work_away_from_the_repository() -> None:
    # The package index shows the README too, where a relative link goes nowhere.
    links = re.findall(r"\]\(([^)]+)\)", README.read_text(encoding="utf-8"))
    assert links
    for link in links:
        assert link.startswith("https://"), link
