"""Every check gives exactly the same answer on both engines.

Nothing here names a check. A new one is covered as soon as its module exists.
"""

import math
from itertools import product
from typing import Any

import polars as pl
import pytest
from conftest import MESSY, Fixtures, find_on_both
from hypothesis import given, settings
from hypothesis import strategies as st

import tickcheck
from tickcheck.checks import registry
from tickcheck.checks.base import AnyCheck, Context
from tickcheck.model import COLUMNS, KINDS, Kind
from tickcheck.sessions import SessionTable

PAIRS = [(name, kind) for name, check in registry().items() for kind in sorted(check.kinds)]


def variants(check: AnyCheck) -> list[dict[str, Any]]:
    """The defaults, and every combination of the switches a check has."""
    switches = [
        name for name, field in check.Params.model_fields.items() if field.annotation is bool
    ]
    return [
        dict(zip(switches, values, strict=True))
        for values in product([False, True], repeat=len(switches))
    ]


def session_choices(check: AnyCheck, kind: Kind) -> list[str | None]:
    """No sessions and New York's, or only New York's when the check can't do without."""
    without = Context(kind=kind, ts_unit="ns")
    params = check.Params.model_validate({})
    if check.problem(params, without) is None:
        return [None, "XNYS"]
    within = Context(kind=kind, ts_unit="ns", sessions=SessionTable.of([(0, 1)], 0, 1))
    assert check.problem(params, within) is None
    return ["XNYS"]


@pytest.mark.parametrize(
    ("name", "kind", "fixture"),
    [(name, kind, fixture) for name, kind in PAIRS for k, fixture in MESSY if k == kind],
)
def test_every_check_identical_across_backends(
    name: str, kind: Kind, fixture: str, messy: Fixtures
) -> None:
    check = registry()[name]
    for sessions, params in product(session_choices(check, kind), variants(check)):
        find_on_both(name, messy(kind)[fixture], kind, sessions, params)


@pytest.mark.parametrize("name", registry())
def test_the_data_above_makes_every_check_find_something(name: str, messy: Fixtures) -> None:
    """Two empty tables are equal too, so equality alone would prove nothing."""
    check = registry()[name]
    for kind in sorted(check.kinds):
        found = 0
        for frame, sessions, params in product(
            messy(kind).values(), session_choices(check, kind), variants(check)
        ):
            found += find_on_both(name, frame, kind, sessions, params).violations.height
        assert found, f"{name} never finds anything in {kind}"


# Few values, so that rows tie, repeat and cross often, and some that floats can't hold exactly.
PRICES = st.sampled_from(
    [None, math.nan, math.inf, 0.0, -0.0, -1.0, 0.1, 0.3, 0.1 + 0.2, 1.0, 1.01, 2.0, 1e-300, 1e15]
)
VALUES: dict[pl.DataType, st.SearchStrategy[Any]] = {
    pl.Float64(): PRICES,
    pl.Int64(): st.sampled_from([None, 0, 1, 2, 3, 5, 6, 2**53 + 1, 2**62]),
    pl.String(): st.sampled_from([None, "", "a", "bid", "ask"]),
}
OPEN = 1_772_807_400 * 10**9
TIMES = st.none() | st.builds(
    lambda base, step: base + step,
    st.sampled_from([OPEN, OPEN + 23_400 * 10**9, OPEN + 3 * 86_400 * 10**9]),
    st.sampled_from([-1, 0, 1, 10**3, 10**9, 60 * 10**9, 3_600 * 10**9]),
)


@st.composite
def tables(draw: st.DrawFn, kind: Kind) -> pl.DataFrame:
    columns = {"ts": TIMES, "symbol": st.sampled_from(["A", "A", "A", "B", None])}
    columns |= {name: VALUES[dtype] for name, dtype in COLUMNS[kind].items()}
    rows = draw(st.lists(st.fixed_dictionaries(columns), max_size=25))
    if draw(st.booleans()):
        rows.sort(key=lambda row: row["ts"] or 0)
    schema = {"ts": pl.Int64, "symbol": pl.String, **COLUMNS[kind]}
    return pl.DataFrame(rows, schema=schema)


@pytest.mark.parametrize(("name", "kind"), PAIRS)
@settings(max_examples=40, deadline=None)
@given(data=st.data())
def test_every_check_identical_on_generated_data(
    name: str, kind: Kind, data: st.DataObject
) -> None:
    check = registry()[name]
    params = data.draw(st.sampled_from(variants(check)))
    sessions = data.draw(st.sampled_from(session_choices(check, kind)))
    find_on_both(name, data.draw(tables(kind)), kind, sessions, params)


@pytest.mark.parametrize("kind", KINDS)
def test_whole_reports_are_identical(kind: Kind, messy: Fixtures) -> None:
    checks = {name: None for name, check in registry().items() if kind in check.kinds}
    config = {"kind": kind, "ts_unit": "ns", "sessions": "XNYS", "checks": checks}
    for frame in messy(kind).values():
        left, right = (
            tickcheck.run(frame, config, backend=backend).model_dump(exclude={"backend"})
            for backend in ("polars", "duckdb")
        )
        assert left == right
        assert not [r for r in left["results"] if r["status"] == "error"]
