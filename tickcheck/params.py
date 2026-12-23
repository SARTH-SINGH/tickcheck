"""Parameter types that checks share: lengths of time and moments, both in nanoseconds."""

import re
from datetime import date
from itertools import pairwise
from typing import Annotated, Final

import polars as pl
from pydantic import BaseModel, BeforeValidator, ConfigDict, PlainSerializer

from tickcheck.model import NS_PER_UNIT, format_ts
from tickcheck.normalize import parse_iso

_NS_PER: Final[dict[str, int]] = {
    "d": NS_PER_UNIT["d"],
    "h": 3600 * 10**9,
    "m": 60 * 10**9,
    "s": 10**9,
    "ms": 10**6,
    "us": 10**3,
    "ns": 1,
}
_UNITS: Final = tuple(_NS_PER)
_PART = r"(\d+)(?:\.(\d+))?\s*([a-z]+)"
_LENGTH = re.compile(rf"{_PART}(?:\s*{_PART})*")


class CheckParams(BaseModel):
    """Base for the parameters of a check. Every field has a default and a description."""

    model_config = ConfigDict(frozen=True, extra="forbid")


def parse_duration(value: object) -> int:
    """`5s`, `1.5h` or `2m 30s` in nanoseconds. A bare number is refused: its unit is unknown.

    Several units go from long to short, and only the last number may have decimals.
    """
    text = value.strip() if isinstance(value, str) else ""
    parts = re.findall(_PART, text) if _LENGTH.fullmatch(text) else []
    places = [_UNITS.index(unit) for _, _, unit in parts if unit in _UNITS]
    if (
        not parts
        or len(places) != len(parts)
        or any(later <= earlier for earlier, later in pairwise(places))
        or any(decimals for _, decimals, _ in parts[:-1])
    ):
        units = ", ".join(_UNITS)
        raise ValueError(f"{value!r} is not a length of time such as 5s or 2m 30s. Units: {units}")
    total, rest = 0, 0
    for whole, decimals, unit in parts:
        ns, rest = divmod(int(whole + decimals) * _NS_PER[unit], int(10 ** len(decimals)))
        total += ns
    if rest or total >= 2**63:
        raise ValueError(f"{value!r} is not a whole number of nanoseconds below 2^63")
    return total


def format_duration(ns: int) -> str:
    """Text that people can read and `parse_duration` turns back into exactly `ns`.

    From a minute on it is split into days, hours, minutes and seconds: `2m 18.5s`. Anything
    shorter is in the largest unit that fits: `2.427947s` or `1.5ms`.
    """
    if ns == 0:
        return "0s"
    parts = []
    for unit in ("d", "h", "m"):
        count, ns = divmod(ns, _NS_PER[unit])
        if count:
            parts.append(f"{count}{unit}")
    if ns:
        fits = (unit for unit in ("s", "ms", "us", "ns") if ns >= _NS_PER[unit])
        unit = "s" if parts else next(fits)
        whole, rest = divmod(ns, _NS_PER[unit])
        decimals = str(rest).zfill(len(str(_NS_PER[unit])) - 1).rstrip("0")
        parts.append(f"{whole}.{decimals}{unit}" if decimals else f"{whole}{unit}")
    return " ".join(parts)


def parse_moment(value: object) -> int:
    """An ISO 8601 time in nanoseconds since 1970 UTC. Without a zone it is UTC."""
    text = value.isoformat() if isinstance(value, date) else value  # YAML makes dates itself.
    found = parse_iso(pl.Series([text])).to_physical()[0] if isinstance(text, str) else None
    if found is None:
        raise ValueError(f"{value!r} is not a time such as 2026-03-08T14:30:00Z")
    return int(found)


Duration = Annotated[int, BeforeValidator(parse_duration), PlainSerializer(format_duration)]
"""A length of time, written like `5s` and held in nanoseconds."""

Moment = Annotated[int, BeforeValidator(parse_moment), PlainSerializer(format_ts)]
"""A point in time, written in ISO 8601 and held in nanoseconds since 1970 UTC."""
