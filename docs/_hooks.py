"""Adds the list of checks to `checks/index.md`, from the pages that are there.

A page under `docs/checks/` needs no edit anywhere else. Its heading is the name in the list, and
the first sentence under "What it finds" is the description.
"""

import re
from typing import Any

_INDEX = "checks/index.md"


def on_page_markdown(markdown: str, *, page: Any, files: Any, **_: Any) -> str:
    if page.file.src_uri != _INDEX:
        return markdown
    pages = sorted(
        (
            file
            for file in files.documentation_pages()
            if file.src_uri.startswith("checks/") and file.src_uri != _INDEX
        ),
        key=lambda file: file.src_uri.rsplit("/", 1)[-1],
    )
    if not pages:
        return f"{markdown}\n\nNo check has a page yet.\n"
    rows = ["| Check | What it finds |", "|---|---|"]
    for file in pages:
        source = file.content_string
        link = file.src_uri.removeprefix("checks/")
        rows.append(f"| [{_title(source, link)}]({link}) | {_summary(source)} |")
    return f"{markdown}\n\n" + "\n".join(rows) + "\n"


def _title(source: str, link: str) -> str:
    heading = re.search(r"^# +(.+)$", source, re.MULTILINE)
    return heading[1].strip() if heading else link.rsplit("/", 1)[-1].removesuffix(".md")


def _summary(source: str) -> str:
    """The first sentence under "What it finds", ready for a table cell."""
    section = re.search(r"^## What it finds\s*\n\s*(.+?)(?:\n\s*\n|\n#|\Z)", source, re.M | re.S)
    if section is None:
        return ""
    paragraph = " ".join(section[1].split())
    # Links are written from the page's own folder, so only their text can be used here.
    paragraph = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", paragraph)
    sentence = re.split(r"(?<=[.!?])\s+(?=[A-Z`])", paragraph)[0]
    # A bar outside code would start a new cell. Inside code it doesn't, and a backslash would show.
    parts = sentence.split("`")
    parts[::2] = [part.replace("|", r"\|") for part in parts[::2]]
    return "`".join(parts)
