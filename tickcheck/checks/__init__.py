"""Every check the library has.

A module anywhere under this package that has a `CHECKS` tuple is found by itself. There is no
list to edit.
"""

import importlib
import pkgutil
from collections.abc import Mapping
from difflib import get_close_matches
from functools import cache
from types import MappingProxyType

from tickcheck.checks.base import AnyCheck
from tickcheck.model import ConfigError


@cache
def registry() -> Mapping[str, AnyCheck]:
    """Every check by name, in alphabetical order."""
    found: dict[str, AnyCheck] = {}
    for module in pkgutil.walk_packages(__path__, f"{__name__}."):
        for check in getattr(importlib.import_module(module.name), "CHECKS", ()):
            if check.name in found:
                raise RuntimeError(f"two checks are called {check.name!r}")
            found[check.name] = check
    return MappingProxyType(dict(sorted(found.items())))


def get_check(name: str) -> AnyCheck:
    """The check with this name."""
    checks = registry()
    if name not in checks:
        close = get_close_matches(name, checks, n=1)
        hint = f"Did you mean {close[0]!r}?" if close else f"There are: {', '.join(checks)}"
        raise ConfigError(f"there is no check {name!r}. {hint}")
    return checks[name]
