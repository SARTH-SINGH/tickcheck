"""The `tickcheck` command.

Exit codes: 0 when the data is fine, 1 when a check of severity `error` failed or a check could not
finish, 2 when the config, the data or the command can't be used.
"""

import inspect
import json
import textwrap
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from tickcheck import __version__
from tickcheck.checks import get_check
from tickcheck.model import Backend, TickcheckError
from tickcheck.runner import run

app = typer.Typer(
    help="Data-quality checks for market data.",
    add_completion=False,
    no_args_is_help=True,
    rich_markup_mode=None,
    pretty_exceptions_enable=False,
)


@contextmanager
def _exit_2_on_mistakes() -> Iterator[None]:
    try:
        yield
    except (TickcheckError, OSError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(2) from error


def _version(wanted: bool) -> None:
    if wanted:
        typer.echo(__version__)
        raise typer.Exit


@app.callback()
def _main(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version, is_eager=True, help="Show the version."),
    ] = False,
) -> None:
    pass


@app.command("run")
def run_command(
    data: Annotated[
        list[str],
        typer.Argument(help="Parquet or CSV files, or patterns. Together they are one table."),
    ],
    config: Annotated[
        Path, typer.Option("--config", "-c", help="What to check, as a YAML or TOML file.")
    ],
    backend: Annotated[Backend, typer.Option(help="The engine that runs the checks.")] = "polars",
    json_out: Annotated[
        Path | None, typer.Option("--json", help="Also write the report as JSON to this file.")
    ] = None,
    html_out: Annotated[
        Path | None, typer.Option("--html", help="Also write the report as HTML to this file.")
    ] = None,
) -> None:
    """Check data files.

    Exits with 0 when the data is fine, 1 when it isn't or a check could not finish, and 2 when the
    config or the data can't be used.
    """
    with _exit_2_on_mistakes():
        report = run(data, config, backend=backend)
        typer.echo(report.to_text(), nl=False)
        if json_out is not None:
            json_out.write_text(report.to_json(), encoding="utf-8")
        if html_out is not None:
            html_out.write_text(report.to_html(), encoding="utf-8")
    raise typer.Exit(report.exit_code)


@app.command()
def explain(check: Annotated[str, typer.Argument(help="The name of a check.")]) -> None:
    """Show what a check looks for, and its settings with their defaults."""
    with _exit_2_on_mistakes():
        found = get_check(check)
    lines = [found.name, f"Works on: {', '.join(sorted(found.kinds))}", ""]
    lines += [inspect.cleandoc(type(found).__doc__ or "It has no description."), ""]
    defaults = found.Params().model_dump(mode="json")
    lines.append("Parameters and their defaults:" if defaults else "It has no parameters.")
    for name, value in defaults.items():
        lines.append(f"  {name}: {json.dumps(value, ensure_ascii=False)}")
        about = found.Params.model_fields[name].description or ""
        lines.append(textwrap.indent(textwrap.fill(about, 90), " " * 6))
    typer.echo("\n".join(lines))
