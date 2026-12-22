"""`assert_tickcheck` for tests about data.

Import it, or take the fixture with the same name, which pytest finds by itself.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol

import pytest

from tickcheck.config import Config
from tickcheck.model import Backend
from tickcheck.normalize import Data
from tickcheck.report import Report
from tickcheck.runner import run


def assert_tickcheck(
    data: Data, config: Config | Mapping[str, Any] | str | Path, *, backend: Backend = "polars"
) -> Report:
    """Fail the test when the report on `data` isn't ok, and show what was found.

    A failed check of severity `warn` or `info` doesn't fail the test. The report is returned, so
    a test can look at those itself.
    """
    __tracebackhide__ = True  # The failure points at the test, not here.
    report = run(data, config, backend=backend)
    if not report.summary.ok:
        raise AssertionError(f"tickcheck found problems\n{report.to_text()}")
    return report


class AssertTickcheck(Protocol):
    """The type of the `assert_tickcheck` fixture."""

    def __call__(
        self,
        data: Data,
        config: Config | Mapping[str, Any] | str | Path,
        *,
        backend: Backend = "polars",
    ) -> Report: ...


@pytest.fixture(scope="session", name="assert_tickcheck")
def _assert_tickcheck() -> AssertTickcheck:
    """Fail the test when tickcheck finds errors in the data."""
    return assert_tickcheck
