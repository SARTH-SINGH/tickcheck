"""What a stranger follows, and what the pages promise to keep."""

import inspect
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import typer.main

import tickcheck
from tickcheck.cli import app
from tickcheck.streaming import Stream

ROOT = Path(__file__).parents[2]
README = ROOT / "README.md"
API = ROOT / "docs" / "api.md"
RAW = "https://raw.githubusercontent.com/broiisapro/tickcheck/main/"


def section(page: Path, title: str) -> str:
    return page.read_text(encoding="utf-8").split(f"\n## {title}\n")[1].split("\n## ")[0]


def blocks(text: str, language: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```$", text, re.MULTILINE | re.DOTALL)


def test_the_readme_walk_to_a_report(tmp_path: Path) -> None:
    text = section(README, "See a report")
    (config,), (shown,) = blocks(text, "yaml"), blocks(text, "text")
    (tmp_path / "checks.yaml").write_text(config, encoding="utf-8")
    programs = {
        "python": [sys.executable],
        "tickcheck": [sys.executable, "-c", "from tickcheck.cli import app; app()"],
    }
    commands = [line for block in blocks(text, "bash") for line in block.splitlines()]
    assert len(commands) == 2

    for command in commands:
        program, *arguments = shlex.split(command)
        done = subprocess.run(
            [*programs[program], *arguments],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    # The last command finds the errors the first one put in, and says so.
    assert done.returncode == 1, done.stderr
    assert done.stdout.endswith(shown)
    assert (tmp_path / "report.html").stat().st_size > 0


@pytest.mark.parametrize("page", [README, ROOT / "docs" / "index.md"], ids=lambda page: page.name)
def test_the_install_steps_start_with_an_environment(page: Path) -> None:
    # Many systems refuse to install a package into their own Python.
    first = blocks(section(page, "Install"), "bash")[0]

    assert first.startswith("python3 -m venv .venv\nsource .venv/bin/activate\npip install ")


def test_the_pictures_in_the_readme_are_in_the_repository() -> None:
    pictures = re.findall(r"!\[[^\]]+\]\(([^)]+)\)", README.read_text(encoding="utf-8"))

    assert pictures
    for address in pictures:
        # Absolute, because the package index shows the README too.
        assert address.startswith(RAW), address
        assert (ROOT / address.removeprefix(RAW)).is_file(), address


def test_the_api_page_names_every_public_name() -> None:
    text = API.read_text(encoding="utf-8")

    for name in tickcheck.__all__:
        assert f"`{name}`" in text, name


def test_the_api_page_names_every_command_and_option() -> None:
    text = API.read_text(encoding="utf-8")
    commands = typer.main.get_command(app).commands  # type: ignore[attr-defined]

    for name, command in commands.items():
        assert f"`tickcheck {name}`" in text, name
        for parameter in command.params:
            for option in (o for o in parameter.opts if o.startswith("--")):
                assert f"`{option}`" in text, f"{name} {option}"


def test_the_readme_runs_the_tests_in_parallel() -> None:
    (commands,) = blocks(section(README, "Development"), "bash")

    assert "uv run pytest -q -n auto" in commands.splitlines()


@pytest.mark.parametrize("library", ["dagster", "pandera"])
def test_the_api_page_names_what_the_pipeline_helpers_offer(library: str) -> None:
    module = pytest.importorskip(f"tickcheck.integrations.{library}")
    offered = [
        name
        for name, value in vars(module).items()
        if inspect.isfunction(value)
        and value.__module__ == module.__name__
        and not name.startswith("_")
    ]
    assert offered
    text = API.read_text(encoding="utf-8")

    for name in offered:
        assert f"`tickcheck.integrations.{library}.{name}`" in text, name


@pytest.mark.parametrize("library", ["dagster", "pandera"])
def test_the_readme_and_home_page_lead_to_the_pipeline_guides(library: str) -> None:
    address = f"https://broiisapro.github.io/tickcheck/integrations/{library}/"

    assert address in section(README, "Documentation")
    assert f"(integrations/{library}.md)" in (ROOT / "docs" / "index.md").read_text("utf-8")


def test_the_api_page_names_the_stream_and_what_it_offers() -> None:
    offered = [name for name in vars(Stream) if not name.startswith("_")]
    assert offered
    text = API.read_text(encoding="utf-8")

    assert "`tickcheck.streaming.Stream`" in text
    for name in offered:
        call = name if isinstance(vars(Stream)[name], property) else f"{name}()"
        assert f"`{call}`" in text, name


@pytest.mark.parametrize("guide", ["streaming", "plugins", "pipelines"])
def test_the_readme_leads_to_the_guides(guide: str) -> None:
    address = f"https://broiisapro.github.io/tickcheck/guide/{guide}/"

    assert address in section(README, "Documentation")
    assert (ROOT / "docs" / "guide" / f"{guide}.md").is_file()


def test_the_limits_point_to_the_stream_for_data_in_chunks() -> None:
    limits = section(README, "Limits")

    assert "`Stream`" in limits
    assert "https://broiisapro.github.io/tickcheck/guide/streaming/" in limits
