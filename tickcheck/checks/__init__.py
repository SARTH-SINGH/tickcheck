"""Every check there is: those of the library, and those of other packages.

A module anywhere under this package that has a `CHECKS` tuple is found by itself. There is no
list to edit.

Another package adds a check with an entry point in the group `tickcheck.checks`. It has the name
of the check and points to its class. One that can't be used is left out, and asking for it by
name says why.
"""

import importlib
import pkgutil
import warnings
from collections.abc import Mapping
from difflib import get_close_matches
from functools import cache
from importlib.metadata import EntryPoint, entry_points
from types import MappingProxyType
from typing import Final

from tickcheck.checks.base import AnyCheck, Check
from tickcheck.model import KINDS, ConfigError

GROUP: Final = "tickcheck.checks"


@cache
def registry() -> Mapping[str, AnyCheck]:
    """Every check that can be used by name, in alphabetical order."""
    found = dict(_own())
    for name in _entries():
        if name not in found and not isinstance(plugin := _plugin(name), str):
            found[name] = plugin
    return MappingProxyType(dict(sorted(found.items())))


def broken_plugins() -> dict[str, str]:
    """Why a check from another package can't be used, by the name of the check."""
    own = _own()
    plugins = {name: _plugin(name) for name in sorted(_entries()) if name not in own}
    return {name: plugin for name, plugin in plugins.items() if isinstance(plugin, str)}


def get_check(name: str) -> AnyCheck:
    """The check with this name. Other packages are only imported for a check of theirs."""
    own, entries = _own(), _entries()
    if name in own:
        if name in entries:
            warnings.warn(
                f"{_source(entries[name])} also has a check {name!r}. "
                "The one that comes with tickcheck is used",
                stacklevel=2,
            )
        return own[name]
    if name in entries:
        plugin = _plugin(name)
        if isinstance(plugin, str):
            raise ConfigError(plugin)
        return plugin
    names = sorted({*own, *entries})
    close = get_close_matches(name, names, n=1)
    hint = f"Did you mean {close[0]!r}?" if close else f"There are: {', '.join(names)}"
    raise ConfigError(f"there is no check {name!r}. {hint}")


@cache
def _own() -> Mapping[str, AnyCheck]:
    found: dict[str, AnyCheck] = {}
    for module in pkgutil.walk_packages(__path__, f"{__name__}."):
        for check in getattr(importlib.import_module(module.name), "CHECKS", ()):
            if check.name in found:
                raise RuntimeError(f"two checks are called {check.name!r}")
            found[check.name] = check
    return MappingProxyType(found)


@cache
def _entries() -> Mapping[str, tuple[EntryPoint, ...]]:
    """What other packages offer, by the name of the check. Nothing is imported yet."""
    found: dict[str, tuple[EntryPoint, ...]] = {}
    for entry in entry_points(group=GROUP):
        found[entry.name] = (*found.get(entry.name, ()), entry)
    return MappingProxyType(found)


@cache
def _plugin(name: str) -> AnyCheck | str:
    """The check from another package, or why it can't be used."""
    entries = _entries()[name]
    if len(entries) > 1:
        return f"the check {name!r} is ambiguous, it comes from {_source(entries)}"
    try:
        return _load(entries[0])
    except Exception as error:  # Whatever is wrong with it must not stop the other checks.
        why = error if isinstance(error, _UnusableError) else f"{type(error).__name__}: {error}"
        text = " ".join(str(why).split())
        return f"the check {name!r} from {_source(entries)} can't be used: {text}"


class _UnusableError(Exception):
    """A plugin that can be imported but isn't a proper check."""


def _load(entry: EntryPoint) -> AnyCheck:
    found = entry.load()
    if not (isinstance(found, type) and issubclass(found, Check)):
        raise _UnusableError(f"{entry.value} is not a subclass of tickcheck.checks.base.Check")
    check: AnyCheck = found()
    if check.name != entry.name:
        raise _UnusableError(f"it calls itself {check.name!r}, not {entry.name!r}")
    unknown = sorted(set(check.kinds) - set(KINDS))
    if unknown:
        raise _UnusableError(f"it works on {', '.join(unknown)}, which is no kind of data")
    check.Params()  # Every parameter needs a default.
    return check


def _source(entries: tuple[EntryPoint, ...]) -> str:
    names = [f"{entry.dist.name} {entry.dist.version}" for entry in entries if entry.dist]
    return f"the package{'s' * (len(names) > 1)} {' and '.join(sorted(names))}"
