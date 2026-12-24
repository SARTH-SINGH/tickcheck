"""The config: what the data is, and which checks to run on it."""

import re
import tomllib
from collections.abc import Hashable, Mapping
from datetime import date
from difflib import get_close_matches
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from tickcheck.model import COLUMNS, ConfigError, Kind, Severity, TimeUnit


class CheckConfig(BaseModel):
    """How one check runs. Its parameters are checked against the check itself."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    severity: Severity = "error"
    params: dict[str, Any] = Field(default_factory=dict)


Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class CalendarSessions(BaseModel):
    """The sessions of an exchange, by its `exchange_calendars` code, such as XNYS."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    calendar: str


class CustomSessions(BaseModel):
    """Sessions written out by hand, in local time."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    timezone: str
    hours: tuple[str, ...] = Field(min_length=1)
    """Such as `09:30-16:00`. More than one makes a break. An end at or before the start is on
    the next day."""
    days: tuple[Weekday, ...] = Field(default=("mon", "tue", "wed", "thu", "fri"), min_length=1)
    """The days on which a session opens."""
    holidays: tuple[date, ...] = ()
    """Days on which none opens."""

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ValueError(f"{value!r} is not a time zone such as America/New_York") from None
        return value

    @field_validator("hours", mode="before")
    @classmethod
    def _one_or_more(cls, value: object) -> object:
        return (value,) if isinstance(value, str) else value

    @field_validator("hours")
    @classmethod
    def _readable(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for item in value:
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d", item):
                raise ValueError(f"{item!r} is not written like 09:30-16:00")
        return value


class Config(BaseModel):
    """A whole config file."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Kind
    columns: dict[str, str] = Field(default_factory=dict)
    """Tickcheck's column name to the name in the data, where they differ."""
    ts_unit: TimeUnit | None = None
    """The unit of whole-number times. Timestamp columns know their own and ignore this."""
    sessions: CalendarSessions | CustomSessions | None = None
    """When the market is open. A plain code means that exchange's calendar."""
    checks: dict[str, CheckConfig] = Field(default_factory=dict)

    @field_validator("sessions", mode="wrap")
    @classmethod
    def _which_sessions(cls, value: object, _: object) -> object:
        # Choosing here, so that a mistake is reported once and not for both forms.
        if isinstance(value, str):
            return CalendarSessions(calendar=value)
        if isinstance(value, Mapping):
            form = CalendarSessions if "calendar" in value else CustomSessions
            return form.model_validate(value)
        if value is None or isinstance(value, CalendarSessions | CustomSessions):
            return value
        raise ValueError("expected a calendar code, or timezone and hours")

    @field_validator("checks", mode="before")
    @classmethod
    def _empty_means_defaults(cls, value: object) -> object:
        if isinstance(value, Mapping):
            return {name: {} if options is None else options for name, options in value.items()}
        return value

    @model_validator(mode="after")
    def _columns_belong_to_the_kind(self) -> "Config":
        known = ["ts", "symbol", *COLUMNS[self.kind]]
        for name in self.columns:
            if name not in known:
                raise ValueError(
                    f"columns: {name!r} is not a column of {self.kind}. It has {', '.join(known)}"
                )
        return self


def load_config(source: "Config | Mapping[str, Any] | str | Path") -> Config:
    """Read a config from a YAML or TOML file, a mapping, or return one unchanged."""
    if isinstance(source, Config):
        return source
    if isinstance(source, Mapping):
        return _validate(source, "config")
    path = Path(source)
    return _validate(_read(path), str(path))


def _known_keys(model: type[BaseModel] | None, parents: list[str]) -> list[str]:
    if model is None:
        return []
    if not parents:
        return sorted(model.model_fields)
    if model is Config:
        if len(parents) == 2 and parents[0] == "checks":
            return sorted(CheckConfig.model_fields)
        if parents == ["sessions"]:
            return sorted({*CalendarSessions.model_fields, *CustomSessions.model_fields})
    return []


def explain(error: ValidationError, model: type[BaseModel] | None = None) -> list[str]:
    """One line for each mistake, naming the key and where it is."""
    lines = []
    for item in error.errors():
        *parents, last = [str(part) for part in item["loc"]] or [""]
        where = f" in {'.'.join(parents)}" if parents else ""
        if item["type"] == "extra_forbidden":
            known = _known_keys(model, parents)
            close = get_close_matches(last, known, n=1) if known else []
            hint = f" Did you mean {close[0]!r}?" if close else ""
            lines.append(f"unknown key {last!r}{where}{hint}")
        elif item["type"] == "missing":
            lines.append(f"missing key {last!r}{where}")
        else:
            place = ".".join([*parents, last])
            message = item["msg"].removeprefix("Value error, ")
            lines.append(f"{place}: {message}" if place else message)
    return lines


def _validate(values: Mapping[str, Any], name: str) -> Config:
    try:
        return Config.model_validate(values)
    except ValidationError as error:
        raise ConfigError(
            "\n".join(f"{name}: {line}" for line in explain(error, model=Config))
        ) from error


def _read(path: Path) -> Mapping[str, Any]:
    suffix = path.suffix.lower()
    if suffix not in (".yaml", ".yml", ".toml"):
        raise ConfigError(f"{path}: a config file ends in .yaml, .yml or .toml")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise ConfigError(f"{path}: {error.strerror or error}") from error
    except UnicodeDecodeError as error:
        raise ConfigError(f"{path}: not UTF-8 text") from error
    try:
        values = tomllib.loads(text) if suffix == ".toml" else yaml.load(text, _Loader)  # noqa: S506 (a safe loader)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path}: not valid TOML: {error}") from error
    except yaml.YAMLError as error:
        raise ConfigError(f"{path}: not valid YAML: {error}") from error
    if not isinstance(values, dict):
        raise ConfigError(f"{path}: expected keys and values at the top level")
    return values


class _Loader(yaml.SafeLoader):
    """Refuses a key that appears twice, where YAML would silently keep the last one."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Hashable, Any]:
        seen = set()
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue
            key = self.construct_object(key_node, deep=True)
            if isinstance(key, Hashable):
                if key in seen:
                    raise yaml.constructor.ConstructorError(
                        None, None, f"{key!r} appears twice", key_node.start_mark
                    )
                seen.add(key)
        return super().construct_mapping(node, deep)
