"""Lengths of time and moments are read exactly, and never guessed."""

from datetime import date, datetime
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from tickcheck.params import (
    CheckParams,
    Duration,
    Moment,
    format_duration,
    parse_duration,
    parse_moment,
)


class Example(CheckParams):
    gap: Duration = parse_duration("5s")
    until: Moment | None = None


@pytest.mark.parametrize(
    ("text", "ns"),
    [
        ("5s", 5 * 10**9),
        ("1.5h", 5400 * 10**9),
        ("250 ms", 250 * 10**6),
        ("0.000000001s", 1),
        ("1d", 86_400 * 10**9),
        ("0s", 0),
        ("1m 30s", 90 * 10**9),
        ("1h30m", 5400 * 10**9),
        ("2d 1.5h", 178_200 * 10**9),
        ("1s 5ms", 1_005_000_000),
    ],
)
def test_lengths(text: str, ns: int) -> None:
    assert parse_duration(text) == ns


@pytest.mark.parametrize(
    "bad",
    [
        *("5", 5, 5.0, "-5s", "5 parsecs", "0.1ns", "999999999d", None, "", " "),
        *("30s 1m", "1m 1m", "1.5h 30m", "1h 30", "1h, 30m", "106751d 86400s"),
    ],
)
def test_unclear_lengths_are_refused(bad: Any) -> None:
    with pytest.raises(ValueError, match="is not"):
        parse_duration(bad)


@given(st.integers(0, 2**63 - 1))
def test_length_text_is_exact(ns: int) -> None:
    assert parse_duration(format_duration(ns)) == ns


@pytest.mark.parametrize(
    ("ns", "text"),
    [
        (0, "0s"),
        (2_427_947_000, "2.427947s"),
        (2_000_000_001, "2.000000001s"),
        (59_999_000_000, "59.999s"),
        (90 * 10**9, "1m 30s"),
        (138_092_814_200, "2m 18.0928142s"),
        (1_772_565_892_080_376_692, "20515d 19h 24m 52.080376692s"),
        (86_400 * 10**9 + 1, "1d 0.000000001s"),
        (120 * 10**9, "2m"),
        (7200 * 10**9, "2h"),
        (3 * 86_400 * 10**9, "3d"),
        (1_500_000, "1.5ms"),
        (50_000, "50us"),
        (999, "999ns"),
    ],
)
def test_lengths_are_easy_to_read(ns: int, text: str) -> None:
    assert format_duration(ns) == text


@pytest.mark.parametrize(
    "value",
    ["2026-03-08T00:00:00Z", "2026-03-08", date(2026, 3, 8), datetime(2026, 3, 8)],
)
def test_moments(value: Any) -> None:
    assert parse_moment(value) == 1_772_928_000 * 10**9


@pytest.mark.parametrize("bad", ["08/03/2026", "9999-12-31", 5, None, "soon"])
def test_unclear_moments_are_refused(bad: Any) -> None:
    with pytest.raises(ValueError, match="is not a time"):
        parse_moment(bad)


def test_params_go_through_json_and_back() -> None:
    params = Example.model_validate({"gap": "1m 30s", "until": "2026-03-08T14:30:00.123456789Z"})
    shown = params.model_dump(mode="json")
    assert shown == {"gap": "1m 30s", "until": "2026-03-08T14:30:00.123456789Z"}
    assert Example.model_validate(shown) == params
    assert Example().gap == 5 * 10**9
    with pytest.raises(ValidationError):
        Example.model_validate({"gapp": "5s"})
