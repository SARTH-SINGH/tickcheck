"""The architecture page only names things that exist."""

import importlib
import re
from pathlib import Path

import pytest

from tickcheck.checks.base import Check
from tickcheck.model import COLUMNS

ROOT = Path(__file__).parent.parent.parent
PAGE = (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")
CODE = sorted(set(re.findall(r"`([^`\n]+)`", re.sub(r"```.*?```", "", PAGE, flags=re.S))))
HOMES = ["checks", "checks.base", "report", "runner", "sessions", "streaming", "synth"]
WORDS = {"row", "symbol", "ts_ns", "pass", "skipped", "CHECKS", "tickcheck.checks"}


@pytest.mark.parametrize("name", CODE)
def test_everything_the_architecture_page_names_exists(name: str) -> None:
    if "/" in name:
        assert (ROOT / name).exists()
        return
    modules = [importlib.import_module(f"tickcheck.{home}") for home in HOMES]
    places = [*modules, Check, importlib.import_module("tickcheck.sessions").SessionTable]
    known = WORDS | set(Check.__annotations__) | {c for kind in COLUMNS.values() for c in kind}
    assert name in known or any(hasattr(place, name) for place in places)
