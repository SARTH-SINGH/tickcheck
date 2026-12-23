"""The code in the README and on the docs pages runs, and prints what they say it prints."""

import os
import re
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

import tickcheck
from tickcheck.checks import registry
from tickcheck.checks.base import Everything, Keys, Rows
from tickcheck.model import KINDS

DOCS = Path(__file__).parents[2] / "docs"
README = DOCS.parent / "README.md"
HOME = DOCS / "index.md"
CONFIGURATION = DOCS / "guide" / "configuration.md"
REPORTS = DOCS / "guide" / "reports.md"
STREAMING = DOCS / "guide" / "streaming.md"
PIPELINES = DOCS / "guide" / "pipelines.md"
PLUGINS = DOCS / "guide" / "plugins.md"
PLUGIN = DOCS.parent / "examples" / "custom_check_plugin"
CLI = "from tickcheck.cli import app; app()"


def blocks(page: Path, language: str) -> list[str]:
    text = page.read_text(encoding="utf-8")
    return re.findall(rf"^```{language}\n(.*?)^```$", text, re.MULTILINE | re.DOTALL)


def examples() -> list[object]:
    """Each program on a page, with the output block that follows it."""
    found = []
    for page in (README, HOME, CONFIGURATION, STREAMING):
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


def run_python(folder: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *arguments],
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.fixture
def example_files(tmp_path: Path) -> Path:
    """The data and the config that the page about reports uses."""
    (config,), (data, empty) = blocks(REPORTS, "yaml"), blocks(REPORTS, "csv")
    (tmp_path / "checks.yaml").write_text(config, encoding="utf-8")
    (tmp_path / "trades.csv").write_text(data, encoding="utf-8")
    (tmp_path / "empty.csv").write_text(empty, encoding="utf-8")
    return tmp_path


def test_the_commands_shown_work(example_files: Path) -> None:
    shown = blocks(REPORTS, "console")
    assert len(shown) >= 3
    for block in shown:
        command, _, output = block.partition("\n")
        program, *arguments = shlex.split(command.removeprefix("$ "))
        assert program == "tickcheck", command

        done = run_python(example_files, "-c", "from tickcheck.cli import app; app()", *arguments)

        # Where the page shows output, it is the whole of it. A command shown alone must succeed.
        if output:
            assert done.stdout == output, done.stderr
        else:
            assert done.returncode == 0, done.stderr


def test_the_pytest_example_fails_on_the_bad_data(example_files: Path) -> None:
    (program,) = blocks(REPORTS, "python")
    (example_files / "test_trades.py").write_text(program, encoding="utf-8")

    done = run_python(example_files, "-m", "pytest", "-q", "-p", "no:cacheprovider")

    assert done.returncode == 1, done.stdout + done.stderr
    assert "price is 0.0" in done.stdout


def test_the_readme_lists_the_checks_there_are() -> None:
    text = README.read_text(encoding="utf-8").split("## Checks\n")[1].split("\n## ")[0]
    listed = dict(re.findall(r"^\| `(\w+)` \| .+? \| (.+?) \|$", text, re.MULTILINE))
    # Not those of plugins, which someone may have installed.
    ours = {
        name: check
        for name, check in registry().items()
        if type(check).__module__.startswith("tickcheck.")
    }
    assert set(listed) == set(ours)
    for name, check in ours.items():
        kinds = "all" if len(check.kinds) == len(KINDS) else ", ".join(sorted(check.kinds))
        assert listed[name] == kinds, name


def test_a_run_that_only_skipped_exits_with_0(example_files: Path) -> None:
    run = "from tickcheck.cli import app; app()"

    done = run_python(example_files, "-c", run, "run", "--config", "checks.yaml", "empty.csv")

    assert done.returncode == 0, done.stderr
    assert done.stdout.endswith("OK: 1 skipped\n")
    assert "`OK: 1 skipped`" in REPORTS.read_text(encoding="utf-8")


def save_files(page: Path, folder: Path) -> None:
    """The config and the data that a page asks you to save."""
    (config,), (data,) = blocks(page, "yaml"), blocks(page, "csv")
    (folder / "checks.yaml").write_text(config, encoding="utf-8")
    (folder / "trades.csv").write_text(data, encoding="utf-8")


def command_and_output(block: str) -> tuple[list[str], str]:
    command, _, output = block.partition("\n")
    program, *arguments = shlex.split(command.removeprefix("$ "))
    assert program == "tickcheck", command
    return arguments, output


def test_the_pipeline_page_does_what_it_shows(tmp_path: Path) -> None:
    save_files(PIPELINES, tmp_path)
    (block,), (program,), (shown,) = (
        blocks(PIPELINES, kind) for kind in ("console", "python", "text")
    )
    arguments, output = command_and_output(block)

    step = run_python(tmp_path, "-c", CLI, *arguments)
    after = run_python(tmp_path, "-c", program)

    assert step.returncode == 1, step.stderr
    assert step.stdout == output
    assert after.stdout == shown, after.stderr


def test_the_plugin_page_does_what_it_shows(tmp_path: Path) -> None:
    save_files(PLUGINS, tmp_path)
    # What installing the example adds, without installing it.
    site = tmp_path / "site"
    info = site / "my_tickcheck_plugin-0.1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Name: my-tickcheck-plugin\nVersion: 0.1.0\n", "utf-8")
    project = tomllib.loads((PLUGIN / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    ((name, target),) = project["entry-points"]["tickcheck.checks"].items()
    (info / "entry_points.txt").write_text(f"[tickcheck.checks]\n{name} = {target}\n", "utf-8")
    env = os.environ | {"PYTHONPATH": os.pathsep.join([str(site), str(PLUGIN)])}

    shown = blocks(PLUGINS, "console")
    assert len(shown) == 2
    for block in shown:
        arguments, output = command_and_output(block)
        done = subprocess.run(
            [sys.executable, "-c", CLI, *arguments],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert done.stdout == output, done.stderr
    (entry,) = blocks(PLUGINS, "toml")
    assert entry in (PLUGIN / "pyproject.toml").read_text(encoding="utf-8")


def test_the_streaming_page_says_what_each_check_keeps() -> None:
    text = STREAMING.read_text(encoding="utf-8")
    listed = dict(re.findall(r"^\| `(\w+)` \| (.+?) \|$", text, re.MULTILINE))
    kept = {}
    for name, check in registry().items():
        if not type(check).__module__.startswith("tickcheck."):
            continue
        match check.lookback(check.Params()):
            case Keys() | Everything():
                kept[name] = "all rows"
            case Rows(count=0):
                kept[name] = "nothing"
            case Rows(count=1, by=by):
                kept[name] = f"the last row of each {' and '.join(by)}"
            case Rows():
                kept[name] = "the last rows of each symbol, as many as its `window`"
    assert listed == kept


def test_the_plugin_page_says_how_to_test_on_both_engines() -> None:
    text = PLUGINS.read_text(encoding="utf-8").split("## Test it\n")[1].split("\n## ")[0]
    (commands,) = re.findall(r"^```bash\n(.*?)^```$", text, re.MULTILINE | re.DOTALL)

    # The DuckDB engine needs its extra, or the test on it fails.
    assert "tickcheck[duckdb]" in commands
    assert "pytest tickcheck/examples/custom_check_plugin" in commands.splitlines()


@pytest.mark.parametrize(
    ("check", "setting", "value"),
    [
        ("stale_quotes", "end", "2026-03-09T21:00:00Z"),
        ("timestamp_resolution", "expected_unit", "ns"),
    ],
)
def test_the_streaming_page_names_the_settings_that_keep_all_rows(
    check: str, setting: str, value: str
) -> None:
    found = registry()[check]
    lookback = found.lookback(found.Params.model_validate({setting: value}))

    assert isinstance(lookback, Everything)
    text = STREAMING.read_text(encoding="utf-8")
    assert f"\n| `{check}` with `{setting}` | all rows |\n" in text
