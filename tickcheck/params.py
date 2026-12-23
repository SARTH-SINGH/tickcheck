"""Parameter types that checks share: lengths of time and moments, both in nanoseconds."""

import re
from datetime import date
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
_LENGTH = re.compile(r"(\d+)(?:\.(\d+))?\s*([a-z]+)")


class CheckParams(BaseModel):
    """Base for the parameters of a check. Every field has a default and a description."""

    model_config = ConfigDict(frozen=True, extra="forbid")


def parse_duration(value: object) -> int:
    """`5s`, `1.5h` or `250ms` in nanoseconds. A bare number is refused: its unit is unknown."""
    found = _LENGTH.fullmatch(value.strip()) if isinstance(value, str) else None
    if found is None or found[3] not in _NS_PER:
        units = ", ".join(_NS_PER)
        raise ValueError(f"{value!r} is not a length of time such as 5s. Units: {units}")
    whole, decimals, unit = found[1], found[2] or "", found[3]
    ns, rest = divmod(int(whole + decimals) * _NS_PER[unit], int(10 ** len(decimals)))
    if rest or ns >= 2**63:
        raise ValueError(f"{value!r} is not a whole number of nanoseconds below 2^63")
    return ns


def format_duration(ns: int) -> str:
    """Text that people can read and `parse_duration` turns back into exactly `ns`.

    Whole days, hours and minutes are written as such: `2h`. Anything else is in the largest of
    the smaller units: `2.427947s`.
    """
    if ns == 0:
        return "0s"
    for unit in ("d", "h", "m"):
        if ns % _NS_PER[unit] == 0:
            return f"{ns // _NS_PER[unit]}{unit}"
    unit = next(unit for unit in ("s", "ms", "us", "ns") if ns >= _NS_PER[unit])
    whole, rest = divmod(ns, _NS_PER[unit])
    decimals = str(rest).zfill(len(str(_NS_PER[unit])) - 1).rstrip("0")
    return f"{whole}.{decimals}{unit}" if decimals else f"{whole}{unit}"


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
