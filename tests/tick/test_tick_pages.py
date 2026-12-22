"""The examples on the docs pages of the tick checks print what the pages say they print."""

import re
import runpy
from pathlib import Path

import pytest

PAGES = sorted((Path(__file__).parents[2] / "docs" / "checks" / "tick").glob("*.md"))


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.stem)
def test_the_example_prints_what_the_page_says(
    page: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = page.read_text(encoding="utf-8")
    pairs = re.findall(r"^```python\n(.*?)^```\n\n^```text\n(.*?)^```$", text, re.M | re.S)
    assert len(pairs) == text.count("```python") > 0
    for program, shown in pairs:
        path = tmp_path / "example.py"
        path.write_text(program, encoding="utf-8")
        runpy.run_path(str(path))
        assert capsys.readouterr().out == shown
