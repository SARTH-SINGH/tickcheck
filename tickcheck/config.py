"""The config: what the data is, and which checks to run on it."""

import tomllib
from collections.abc import Hashable, Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from tickcheck.model import COLUMNS, ConfigError, Kind, Severity, TimeUnit


class CheckConfig(BaseModel):
    """How one check runs. Its parameters are checked against the check itself."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    severity: Severity = "error"
    params: dict[str, Any] = Field(default_factory=dict)


class Config(BaseModel):
    """A whole config file."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Kind
    columns: dict[str, str] = Field(default_factory=dict)
    """Tickcheck's column name to the name in the data, where they differ."""
    ts_unit: TimeUnit | None = None
    """The unit of whole-number times. Timestamp columns know their own and ignore this."""
    checks: dict[str, CheckConfig] = Field(default_factory=dict)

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


def explain(error: ValidationError) -> list[str]:
    """One line for each mistake, naming the key and where it is."""
    lines = []
    for item in error.errors():
        *parents, last = [str(part) for part in item["loc"]] or [""]
        where = f" in {'.'.join(parents)}" if parents else ""
        if item["type"] == "extra_forbidden":
            lines.append(f"unknown key {last!r}{where}")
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
        raise ConfigError("\n".join(f"{name}: {line}" for line in explain(error))) from error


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
