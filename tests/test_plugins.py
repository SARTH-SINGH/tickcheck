"""Checks from other packages, and packages that are broken."""

import importlib
import sys
import tomllib
from collections.abc import Callable, Iterator
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path

import polars as pl
import pytest
from conftest import MESSY, find_on_both
from typer.testing import CliRunner

import tickcheck
from tickcheck import checks
from tickcheck.cli import app
from tickcheck.model import ConfigError
from tickcheck.profile import suggest

EXAMPLE = Path(__file__).parent.parent / "examples" / "custom_check_plugin"
GOOD = "from my_custom_check import *\nclass Good(MyCustomCheck):\n    name = 'good'\n"
Install = Callable[[str, str, str], None]


def forget() -> None:
    for cached in (checks.registry, checks._entries, checks._plugin):
        cached.cache_clear()


@pytest.fixture
def install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Install]:
    """Put a package where Python finds it, as an installer would, but without a network."""
    before = set(sys.modules)

    def ours(group: str) -> list[EntryPoint]:
        """Not those of plugins that happen to be installed."""
        entries = entry_points(group=group)
        return [e for e in entries if e.dist and str(e.dist.locate_file("")).startswith(home)]

    home = str(tmp_path)
    monkeypatch.setattr(checks, "entry_points", ours)
    monkeypatch.syspath_prepend(str(EXAMPLE))

    def put(package: str, entries: str, code: str = "") -> None:
        folder = tmp_path / package
        about = folder / f"{package}-1.0.dist-info"
        about.mkdir(parents=True)
        (about / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {package}\nVersion: 1.0\n")
        (about / "entry_points.txt").write_text(f"[tickcheck.checks]\n{entries}\n")
        (folder / f"{package}_code.py").write_text(code)
        monkeypatch.syspath_prepend(str(folder))
        importlib.invalidate_caches()
        forget()

    yield put
    for name in set(sys.modules) - before:
        if name == "my_custom_check" or name.endswith("_code"):
            del sys.modules[name]
    forget()


@pytest.fixture
def example(install: Install) -> None:
    project = tomllib.loads((EXAMPLE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    entries = project["entry-points"]["tickcheck.checks"]
    install("example", "\n".join(f"{name} = {value}" for name, value in entries.items()), "")


@pytest.mark.usefixtures("example")
def test_the_example_is_found_and_explained() -> None:
    result = CliRunner().invoke(app, ["explain", "my_custom_check"])
    assert result.exit_code == 0, result.output
    assert "A trade is a violation when its size is above `max_size`." in result.output
    assert "max_size: 1000000.0" in result.output


@pytest.mark.usefixtures("example")
def test_the_example_gives_the_same_on_both_engines() -> None:
    frame = MESSY["trades", "messy"]
    found = find_on_both("my_custom_check", frame, "trades", None, {"max_size": 40.1})
    assert found.violations["row"].to_list() == (
        frame.with_row_index().filter(pl.col("size").fill_nan(None) > 40.1)["index"].to_list()
    )
    assert found.violations.height


@pytest.mark.usefixtures("example")
def test_the_example_works_in_a_config_and_a_suggested_one() -> None:
    frame = MESSY["trades", "messy"]
    setup = {"kind": "trades", "ts_unit": "ns", "checks": {"my_custom_check": None}}
    assert tickcheck.run(frame, setup).summary.passed == 1
    assert "my_custom_check" in suggest(frame, {"kind": "trades", "ts_unit": "ns"}).config.checks
    assert list(checks.registry()) == sorted(checks.registry())


BROKEN = {
    "no module": ("good = nowhere:Good", "", "No module named 'nowhere'"),
    "no class": ("good = broken_code:Good", "", "has no attribute 'Good'"),
    "error": ("good = broken_code:Good", "1 / 0", "ZeroDivisionError: division by zero"),
    "typing mistake": ("good = broken_code:Good", "def", "SyntaxError"),
    "not a check": ("good = broken_code:Good", "class Good: pass", "is not a subclass of"),
    "an object": ("good = broken_code:good", GOOD + "good = Good()", "is not a subclass of"),
    "other name": ("better = broken_code:Good", GOOD, "calls itself 'good', not 'better'"),
    "half a check": (
        "good = broken_code:Good",
        "from tickcheck.checks.base import *\nclass Good(Check):\n    name = 'good'\n",
        "abstract",
    ),
    "no name": (
        "good = broken_code:Good",
        "from my_custom_check import *\nclass Good(MyCustomCheck):\n    name = None\n",
        "calls itself None",
    ),
    "unknown kind": (
        "good = broken_code:Good",
        GOOD + "    kinds = frozenset({'trade'})\n",
        "works on trade, which is no kind of data",
    ),
    "a parameter without a default": (
        "good = broken_code:Good",
        GOOD + "    class Params(CheckParams):\n        size: int\n",
        "size",
    ),
}


@pytest.mark.parametrize("case", BROKEN)
def test_a_broken_plugin_says_why_and_stops_nothing_else(case: str, install: Install) -> None:
    entry, code, why = BROKEN[case]
    install("fine", "fine = fine_code:Fine", GOOD.replace("Good", "Fine").replace("good", "fine"))
    install("broken", entry, code)
    name = entry.split(" ")[0]

    with pytest.raises(ConfigError) as caught:
        checks.get_check(name)
    assert str(caught.value).startswith(f"the check {name!r} from the package broken 1.0 can't be")
    assert why in str(caught.value)
    assert "\n" not in str(caught.value)

    result = CliRunner().invoke(app, ["explain", name])
    assert (result.exit_code, result.stdout) == (2, "")
    assert "broken 1.0" in result.stderr

    assert checks.get_check("fine").name == "fine"
    assert checks.get_check("sequence_gaps").name == "sequence_gaps"
    assert name not in checks.registry()
    assert {"fine", "sequence_gaps"} <= set(checks.registry())
    suggestion = suggest(MESSY["trades", "messy"], {"kind": "trades", "ts_unit": "ns"})
    assert "fine" in suggestion.config.checks
    assert why in suggestion.left_out[name]


def test_two_packages_with_the_same_check(install: Install) -> None:
    """Which one it would be could change with the order of installation."""
    install("one", "good = one_code:Good", GOOD)
    install("two", "good = two_code:Good", GOOD)
    with pytest.raises(ConfigError, match=r"from the packages one 1\.0 and two 1\.0"):
        checks.get_check("good")


def test_a_plugin_cannot_replace_a_check_of_the_library(install: Install) -> None:
    own = checks.get_check("sequence_gaps")
    install("taken", "sequence_gaps = taken_code:Good", "1 / 0")
    with pytest.warns(UserWarning, match=r"taken 1\.0 also has a check 'sequence_gaps'"):
        assert checks.get_check("sequence_gaps") is own
    assert checks.registry()["sequence_gaps"] is own


def test_a_plugin_is_only_imported_when_it_is_needed(install: Install) -> None:
    install("heavy", "good = heavy_code:Good", GOOD)
    frame = MESSY["trades", "messy"]
    tickcheck.run(frame, {"kind": "trades", "ts_unit": "ns", "checks": {"sequence_gaps": None}})
    assert "heavy_code" not in sys.modules


def test_an_unknown_name_also_gets_hints_about_plugins(install: Install) -> None:
    install("fine", "size_limit = fine_code:Good", GOOD)
    with pytest.raises(ConfigError, match="Did you mean 'size_limit'"):
        checks.get_check("size_limits")
