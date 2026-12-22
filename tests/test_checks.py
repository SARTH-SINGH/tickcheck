"""Every check follows the rules of the interface and has a complete page in the docs."""

from pathlib import Path

import polars as pl
import pytest

from tickcheck.checks import get_check, registry
from tickcheck.model import KINDS, ConfigError
from tickcheck.params import CheckParams

DOCS = Path(__file__).parent.parent / "docs" / "checks"
SECTIONS = ["What it finds", "Definition", "Parameters", "Example that fails", "Limits"]


def test_the_registry_finds_checks_by_itself() -> None:
    assert "nonpositive_values" in registry()
    assert list(registry()) == sorted(registry())
    with pytest.raises(ConfigError, match="Did you mean 'nonpositive_values'"):
        get_check("nonpositive_vals")


@pytest.mark.parametrize("name", registry())
def test_every_check_follows_the_interface(name: str) -> None:
    check = registry()[name]
    assert check.kinds
    assert check.kinds <= set(KINDS)
    allowed = {pl.Int64(), pl.Float64(), pl.String(), pl.Boolean()}
    assert set(check.fields.values()) <= allowed
    assert not {"row", "symbol", "ts_ns"} & set(check.fields)
    assert issubclass(check.Params, CheckParams)
    assert type(check).__doc__, "`tickcheck explain` prints the docstring of the class"
    for field, info in check.Params.model_fields.items():
        assert not info.is_required(), f"{field} has no default"
        assert info.description, f"{field} has no description"


@pytest.mark.parametrize("name", registry())
def test_every_check_has_a_complete_page(name: str) -> None:
    pages = list(DOCS.rglob(f"{name}.md"))
    assert len(pages) == 1, f"docs/checks/**/{name}.md"
    text = pages[0].read_text(encoding="utf-8")
    headings = [line[3:] for line in text.splitlines() if line.startswith("## ")]
    assert headings == SECTIONS
    for field in registry()[name].Params.model_fields:
        assert f"`{field}`" in text, f"the page doesn't mention {field}"
    assert "scores.md" in text
