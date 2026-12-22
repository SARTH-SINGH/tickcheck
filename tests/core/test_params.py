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
    ],
)
def test_lengths(text: str, ns: int) -> None:
    assert parse_duration(text) == ns


@pytest.mark.parametrize("bad", ["5", 5, 5.0, "-5s", "5 parsecs", "0.1ns", "999999999d", None, ""])
def test_unclear_lengths_are_refused(bad: Any) -> None:
    with pytest.raises(ValueError, match="is not"):
        parse_duration(bad)


@given(st.integers(0, 2**63 - 1))
def test_length_text_is_exact(ns: int) -> None:
    assert parse_duration(format_duration(ns)) == ns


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
    params = Example.model_validate({"gap": "90s", "until": "2026-03-08T14:30:00.123456789Z"})
    shown = params.model_dump(mode="json")
    assert shown == {"gap": "90s", "until": "2026-03-08T14:30:00.123456789Z"}
    assert Example.model_validate(shown) == params
    assert Example().gap == 5 * 10**9
    with pytest.raises(ValidationError):
        Example.model_validate({"gapp": "5s"})
