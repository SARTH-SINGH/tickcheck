"""The shared words fit together, and time text is exact."""

import pytest

from tickcheck.model import COLUMNS, KINDS, OPTIONAL, format_ts


@pytest.mark.parametrize(
    ("ns", "text"),
    [
        (0, "1970-01-01T00:00:00.000000000Z"),
        (-1, "1969-12-31T23:59:59.999999999Z"),
        (1_772_980_200_123_456_789, "2026-03-08T14:30:00.123456789Z"),
        (2**63 - 1, "2262-04-11T23:47:16.854775807Z"),
        (-(2**63), "1677-09-21T00:12:43.145224192Z"),
    ],
)
def test_time_text_keeps_every_nanosecond(ns: int, text: str) -> None:
    assert format_ts(ns) == text


def test_every_kind_has_columns() -> None:
    assert set(COLUMNS) == set(OPTIONAL) == set(KINDS) == {"trades", "quotes", "book_l2", "bars"}
    for kind in KINDS:
        assert OPTIONAL[kind] < set(COLUMNS[kind])
