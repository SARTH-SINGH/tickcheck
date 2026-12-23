"""The HTML report is one safe page that needs nothing else."""

import re
from html.parser import HTMLParser

import polars as pl
import pytest

import tickcheck
from tickcheck.report import CheckResult, Report, Sample, Summary

HOSTILE = "<script>alert('x')</script>\"&"
TAGS = {"html", "head", "meta", "title", "style", "body", "header", "main", "footer", "section"}
TAGS |= {"h1", "h2", "h3", "p", "span", "a", "code"}
TAGS |= {"table", "thead", "tbody", "tr", "th", "td"}
EMPTY_TAGS = {"meta"}


class Page(HTMLParser):
    """Collects what a browser would see, and fails on tags that aren't closed."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.tags: set[str] = set()
        self.attributes: list[tuple[str, str]] = []
        self.words = ""
        self.open: list[str] = []
        self.feed(text)
        self.close()
        assert self.open == []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.add(tag)
        self.attributes += [(name, value or "") for name, value in attrs]
        if tag not in EMPTY_TAGS:
            self.open.append(tag)

    def handle_endtag(self, tag: str) -> None:
        assert self.open.pop() == tag

    def handle_data(self, data: str) -> None:
        if self.open and self.open[-1] != "style":
            self.words += data


def page(report: Report) -> Page:
    return Page(report.to_html())


def report_with(text: str) -> Report:
    """Every place where text can reach the page holds `text`."""
    sample = Sample(row=1234, symbol=text, ts_ns=0, fields={"side": text}, message=text)
    shared = {"severity": "error", "rows_checked": 5000, "rows_skipped": 7}
    results = (
        CheckResult(
            check=f"a{text}",
            status="fail",
            params={text: text, "deep": [text]},
            violations=3000,
            samples=(sample, Sample(row=None, symbol=None, ts_ns=None, fields={}, message="")),
            **shared,
        ),
        CheckResult(
            check="b", status="error", params={}, violations=0, samples=(), error=text, **shared
        ),
        CheckResult(check="c", status="pass", params={}, violations=0, samples=(), **shared),
        CheckResult(check="d", status="skipped", params={}, violations=0, samples=(), **shared),
    )
    return Report(
        tickcheck_version=text,
        kind="trades",
        backend="duckdb",
        rows=5007,
        symbols=1,
        first_ts=text,
        last_ts=text,
        results=results,
        summary=Summary.of(results),
    )


@pytest.mark.parametrize("backend", ["polars", "duckdb"])
def test_a_symbol_named_script_shows_as_text(backend: tickcheck.runner.Backend) -> None:
    data = pl.DataFrame({"ts": ["2026-03-09"], "symbol": ["<script>"], "price": [0.0], "size": [1]})
    config = {"kind": "trades", "checks": {"nonpositive_values": None}}
    html = tickcheck.run(data, config, backend=backend).to_html()
    assert "<script" not in html
    assert "<script>" in Page(html).words


def test_all_text_is_escaped_everywhere() -> None:
    got = page(report_with(HOSTILE))
    assert got.tags <= TAGS
    # Check name twice, in the heading and the settings; symbol; message; error; version; 2 times.
    assert got.words.count(HOSTILE) >= 8
    assert not [value for _, value in got.attributes if "alert" in value]


def test_control_characters_are_written_out() -> None:
    html = report_with("a\x00b\x1b[2J\u202ec").to_html()
    assert "a\\x00b\\x1b[2J\\u202ec" in html
    assert not re.search(r"[\x00-\x09\x0b-\x1f\u202e]", html)


def test_the_page_needs_nothing_else() -> None:
    html = report_with("x").to_html()
    got = Page(html)
    links = [value for name, value in got.attributes if name in ("href", "src", "action")]
    assert links
    ids = {f"#{value}" for name, value in got.attributes if name == "id"}
    assert set(links) == ids
    assert "default-src 'none'" in html
    for outside in ("://", "url(", "@import", "<link", "<script", "<img"):
        assert outside not in html


def test_rows_and_short_symbols_stay_on_one_line() -> None:
    """A browser breaks any other cell at any letter, so that long text can't widen the page."""
    html = report_with("x").to_html()
    assert ".time, .row { white-space: nowrap; }" in html
    assert ".symbol { min-width: 7rem; }" in html
    assert '<td class="row" data-name="Row">1234</td>' in html
    assert '<td class="symbol" data-name="Symbol">x</td>' in html


def test_it_shows_every_result() -> None:
    words = " ".join(page(report_with("x")).words.split())
    assert "Not OK 1 failed, 1 could not finish, 1 passed, 1 skipped" in words
    assert "trades, 5,007 rows, 1 symbol, x to x" in words
    assert "3,000 violations in 5,000 rows (7 skipped)" in words
    assert "The first 2 of 3,000." in words
    assert "could not finish: x" in words
    assert "1234 x 1970-01-01T00:00:00.000000000Z x" in words
    assert "none no symbol no time" in words


def test_a_report_without_problems() -> None:
    data = pl.DataFrame({"ts": ["2026-03-09"], "symbol": ["A"], "price": [1.0], "size": [1]})
    config = {"kind": "trades", "checks": {"nonpositive_values": {"severity": "warn"}}}
    words = page(tickcheck.run(data, config)).words
    assert "Not OK" not in words
    assert "What was found" not in words
    failed = tickcheck.run(data.with_columns(price=0.0), config)
    words = " ".join(page(failed).words.split())
    assert words.startswith("OK: trades data quality OK 1 failed")
    assert "fail (warn)" in words


def test_the_same_report_gives_the_same_page() -> None:
    assert report_with("x").to_html() == report_with("x").to_html()


def test_the_text_form_writes_control_characters_out() -> None:
    text = report_with("a\x1b[2J\nb").to_text()
    assert "\x1b" not in text
    assert "a\\x1b[2J\\nb" in text
    assert "and 2,998 more" in text
