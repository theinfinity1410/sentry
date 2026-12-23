"""Strict loading for explicitly selected runtime configuration files."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import re

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _mapping_without_duplicates(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    result: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in result
        except TypeError as exc:
            raise yaml.constructor.ConstructorError("while constructing a mapping", node.start_mark,
                                                    "found an unhashable key", key_node.start_mark) from exc
        if duplicate:
            raise yaml.constructor.ConstructorError("while constructing a mapping", node.start_mark,
                                                    f"found duplicate key {key!r}", key_node.start_mark)
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping_without_duplicates)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class RepositorySettings(_StrictModel):
    kind: str = Field(min_length=1)
    root: Path | None = None
    exclude: list[str] = Field(default_factory=list)

    @field_validator("root", mode="before")
    @classmethod
    def parse_root(cls, value: Any) -> Any:
        if value is None or isinstance(value, Path):
            return value
        if isinstance(value, str) and value.strip() and "\x00" not in value:
            return Path(value)
        raise ValueError("root must be a path string")

    @field_validator("exclude")
    @classmethod
    def validate_exclude(cls, values: list[str]) -> list[str]:
        if any(not item or "\x00" in item for item in values):
            raise ValueError("exclude entries must be non-empty path patterns")
        return values


class ProfileSettings(_StrictModel):
    allow: list[str] = Field(default_factory=list)
    read_paths: dict[str, list[str]] = Field(default_factory=dict)
    max_calls: int = Field(ge=0)
    tool_limits: dict[str, int] = Field(default_factory=dict)
    max_cost: float | None = Field(default=None, ge=0)

    @field_validator("allow")
    @classmethod
    def validate_allow(cls, values: list[str]) -> list[str]:
        if any(not item or item.strip() != item for item in values):
            raise ValueError("allow entries must be non-empty tool IDs")
        if len(values) != len(set(values)):
            raise ValueError("duplicate tool IDs in allow")
        return values

    @field_validator("tool_limits")
    @classmethod
    def validate_limits(cls, values: dict[str, int]) -> dict[str, int]:
        if any(not key or value < 0 for key, value in values.items()):
            raise ValueError("tool limits need non-empty IDs and non-negative values")
        return values


class RuntimeConfig(_StrictModel):
    version: int
    repositories: dict[str, RepositorySettings] = Field(default_factory=dict)
    profiles: dict[str, ProfileSettings]
    source: Path

    @model_validator(mode="after")
    def validate_references(self) -> "RuntimeConfig":
        if self.version != 1:
            raise ValueError(f"unsupported config version: {self.version}")
        if not self.profiles:
            raise ValueError("at least one profile is required")
        for name, repo in self.repositories.items():
            if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
                raise ValueError("invalid repository name")
            if repo.kind == "local" and repo.root is None:
                raise ValueError(f"local repository {name!r} requires root")
            if repo.kind != "local" and repo.root is not None:
                raise ValueError(f"custom repository {name!r} must not define root")
        for name, profile in self.profiles.items():
            if not name:
                raise ValueError("profile names must be non-empty")
            for repo_name in profile.read_paths:
                if repo_name not in self.repositories:
                    raise ValueError(f"profile {name!r} references unknown repository {repo_name!r}")
            for tool_id in [*profile.allow, *profile.tool_limits]:
                if not re.fullmatch(r"repo\.[A-Za-z0-9_-]+\.(list|read|search)", tool_id):
                    raise ValueError("unsupported Phase 1 repository grant")
                if tool_id.startswith("repo."):
                    parts = tool_id.split(".")
                    if len(parts) < 3 or parts[1] not in self.repositories:
                        raise ValueError(f"profile {name!r} references unknown repository in tool {tool_id!r}")
        return self


def load_config(path: str | Path) -> RuntimeConfig:
    """Load a versioned YAML config from exactly ``path``; never search for one."""
    config_path = Path(path).expanduser().resolve()
    try:
        with config_path.open("r", encoding="utf-8") as stream:
            raw = yaml.load(stream, Loader=_UniqueKeyLoader)
    except OSError:
        raise
    if not isinstance(raw, Mapping):
        raise ValueError("runtime config must be a YAML mapping")
    # Source is runtime metadata, not a user-configurable field.
    if "source" in raw:
        raise ValueError("unknown config field: source")
    try:
        config = RuntimeConfig.model_validate({**raw, "source": config_path})
    except ValidationError as exc:
        raise ValueError(f"invalid runtime config {config_path}: {exc}") from exc
    base = config_path.parent
    repositories = {
        name: settings.model_copy(update={"root": (base / settings.root).resolve() if settings.root and not settings.root.is_absolute() else settings.root.resolve() if settings.root else None})
        for name, settings in config.repositories.items()
    }
    return config.model_copy(update={"repositories": repositories})


__all__ = ["ProfileSettings", "RepositorySettings", "RuntimeConfig", "load_config"]
