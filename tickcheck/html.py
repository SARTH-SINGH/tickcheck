"""The report as one HTML page.

The page has its styles inside, runs no script and loads nothing, so it can be mailed or kept as a
build artifact. Its content security policy makes the browser enforce that. All text that comes
from the data is escaped by the template engine.
"""

import json
from functools import cache
from typing import TYPE_CHECKING

from jinja2 import Environment, PackageLoader, StrictUndefined, Template
from markupsafe import Markup

from tickcheck.report import visible

if TYPE_CHECKING:
    from tickcheck.report import Report


@cache
def _template() -> Template:
    def readable(value: object) -> object:
        return value if isinstance(value, Markup) else visible(value)

    environment = Environment(
        loader=PackageLoader("tickcheck"),
        autoescape=True,
        finalize=readable,  # Runs on everything that is put into the page.
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    environment.filters["setting"] = lambda value: json.dumps(value, ensure_ascii=False)
    return environment.get_template("report.html.j2")


def render(report: "Report") -> str:
    """The whole page as text."""
    return _template().render(report=report)
