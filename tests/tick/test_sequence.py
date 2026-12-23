"""`sequence_gaps`, on both engines."""

from typing import Any

import polars as pl
import pytest
from conftest import Finder

import tickcheck
from tickcheck.checks import get_check
from tickcheck.model import Kind
from tickcheck.streaming import Stream


def feed(
    seq: list[int | None], channel: list[str | None] | None = None, symbol: list[Any] | None = None
) -> pl.DataFrame:
    n = len(seq)
    return pl.DataFrame(
        {
            "ts": range(n),
            "symbol": symbol or ["A"] * n,
            "price": [1.0] * n,
            "size": [1.0] * n,
            "seq": pl.Series(seq, dtype=pl.Int64),
            "channel": pl.Series(channel or [None] * n, dtype=pl.String),
        }
    )


def gaps(find: Finder, data: pl.DataFrame, kind: Kind = "trades") -> list[tuple[int, int, int]]:
    got = find("sequence_gaps", data, kind=kind)
    return [(v["row"], v["expected"], v["received"]) for v in got]


def test_single_gap_reports_expected_and_received(find: Finder) -> None:
    data = feed([100, 101, 103, 104])
    assert gaps(find, data) == [(2, 102, 103)]
    [violation] = find("sequence_gaps", data)
    message = get_check("sequence_gaps").describe(violation)
    assert message == "expected 102, received 103 (1 missing)"


def test_numbers_above_2_to_the_53_stay_exact(find: Finder) -> None:
    big = 2**53
    assert gaps(find, feed([big, big + 1, big + 3])) == [(2, big + 2, big + 3)]
    assert gaps(find, feed([2**62, 2**62 + 1, 2**62 + 2])) == []


def test_numbers_at_the_ends_of_64_bits(find: Finder) -> None:
    low, high = -(2**63), 2**63 - 1
    assert gaps(find, feed([high, high, low, high])) == [(3, low + 1, high)]


def test_repeats_and_steps_back_are_not_gaps(find: Finder) -> None:
    assert gaps(find, feed([5, 5, 6, 3, 4, 5])) == []


def test_after_a_step_back_counting_goes_on_from_there(find: Finder) -> None:
    assert gaps(find, feed([5, 3, 6])) == [(2, 4, 6)]


def test_each_channel_counts_for_itself(find: Finder) -> None:
    data = feed([1, 50, 2, 51, 4, 52], channel=["x", "y", "x", "y", "x", "y"])
    assert gaps(find, data) == [(4, 3, 4)]


def test_rows_without_a_channel_are_one_channel(find: Finder) -> None:
    data = feed([1, 50, 2, 51, 3, 53], channel=["x", None, "x", None, "x", None])
    assert gaps(find, data) == [(5, 52, 53)]


def test_each_symbol_counts_for_itself(find: Finder) -> None:
    data = feed([1, 50, 2, 51, 4, 52], symbol=["A", "B", "A", "B", "A", "B"])
    assert gaps(find, data) == [(4, 3, 4)]


def test_rows_without_a_number_are_passed_over(find: Finder) -> None:
    assert gaps(find, feed([1, None, 2, None, 4])) == [(4, 3, 4)]


@pytest.mark.parametrize("step", [1, 2])
def test_the_rows_of_a_snapshot_share_their_number(find: Finder, step: int) -> None:
    book = feed([1, 1, 1, 1 + step, 1 + step]).with_columns(side=pl.lit("bid"))
    assert gaps(find, book, "book_l2") == ([(3, 2, 3)] if step == 2 else [])


def test_in_chunks_only_the_last_row_of_each_channel_is_kept() -> None:
    rows = 400
    data = pl.DataFrame(
        {
            "ts": [f"2026-03-09T13:{at // 60:02}:{at % 60:02}Z" for at in range(rows)],
            "symbol": ["A", "A", "A", "B"] * 100,
            "price": [1.0] * rows,
            "size": [1.0] * rows,
            # Four series in turns, each far from the others. Two of them skip a number.
            "seq": [at // 4 + 1_000 * (at % 4) + (at in (201, 399)) for at in range(rows)],
            "channel": ["x", "y", None, None] * 100,
        }
    )
    config = {"kind": "trades", "checks": {"sequence_gaps": None}}
    stream = Stream(config)
    for at in range(0, rows, 7):
        stream.add(data[at : at + 7])

    assert stream.rows_kept == 4
    report = stream.report()
    assert [sample.row for sample in report.results[0].samples] == [201, 399]
    assert report == tickcheck.run(data, config)
