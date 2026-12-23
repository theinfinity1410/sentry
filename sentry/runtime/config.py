"""Strict loading for explicitly selected runtime configuration files."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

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
    resource_uris: dict[str, list[str]] = Field(default_factory=dict)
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


_Env = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
_Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]+$")]
_Nonempty = Annotated[str, Field(min_length=1, pattern=r"^\S+$")]
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def validate_destination(url: str, allowed_hosts: list[str]) -> None:
    """Match exact DNS names or IPs, with cleartext limited to loopback."""
    if not url.isascii() or "\\" in url or any(ord(c) <= 32 or ord(c) == 127 for c in url):
        raise ValueError("invalid destination")
    parts = urlsplit(url)
    if (not parts.hostname or parts.hostname not in allowed_hosts
            or parts.username is not None or parts.port == 0
            or "%" in parts.netloc or "?" in url or "#" in url):
        raise ValueError("destination must be explicitly allowed and credential-free")
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in _LOOPBACK):
        raise ValueError("remote destinations require HTTPS")


class _Upstream(_StrictModel):
    read_only: list[_Name] = Field(default_factory=list)
    timeout: float = Field(default=10.0, gt=0)

    @field_validator("read_only")
    @classmethod
    def unique_tools(cls, names: list[str]) -> list[str]:
        if len(set(names)) != len(names):
            raise ValueError("duplicate read-only classification")
        return names


class StdioSettings(_Upstream):
    transport: Literal["stdio"]
    argv: list[str] = Field(min_length=1)
    env: list[_Env] = Field(default_factory=list)

    @field_validator("argv")
    @classmethod
    def check_command(cls, argv: list[str]) -> list[str]:
        if not argv[0].strip() or any("\x00" in arg for arg in argv):
            raise ValueError("invalid upstream command")
        return argv


class HttpSettings(_Upstream):
    transport: Literal["http"]
    url: str
    allowed_hosts: list[_Nonempty] = Field(min_length=1)
    token_env: _Env

    @model_validator(mode="after")
    def check_destination(self) -> "HttpSettings":
        validate_destination(self.url, self.allowed_hosts)
        return self


class HttpServerSettings(_StrictModel):
    host: Literal["127.0.0.1", "::1", "localhost"] = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    origins: list[_Nonempty] = Field(min_length=1)
    issuer: _Nonempty
    audience: _Nonempty
    key_env: _Env
    scopes: list[_Nonempty] = Field(min_length=1)
    principals: dict[_Nonempty, list[_Nonempty]] = Field(min_length=1)
    max_sessions: int = Field(default=32, ge=1, le=1024)
    session_ttl: int = Field(default=900, ge=1, le=86400)

    @field_validator("origins")
    @classmethod
    def check_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            parts = urlsplit(origin)
            validate_destination(origin, [parts.hostname or ""])
            if parts.path or "*" in origin:
                raise ValueError("expected exact origin")
        return origins


class RuntimeConfig(_StrictModel):
    version: int
    upstreams: dict[_Name, Annotated[StdioSettings | HttpSettings, Field(discriminator="transport")]] = Field(default_factory=dict)
    http: HttpServerSettings | None = None
    repositories: dict[str, RepositorySettings] = Field(default_factory=dict)
    profiles: dict[str, ProfileSettings]
    source: Path

    @model_validator(mode="after")
    def validate_references(self) -> "RuntimeConfig":
        if self.version != 1:
            raise ValueError(f"unsupported config version: {self.version}")
        if not self.profiles:
            raise ValueError("at least one profile is required")
        if self.http:
            for profiles in self.http.principals.values():
                if not profiles or not set(profiles) <= self.profiles.keys():
                    raise ValueError("invalid HTTP principal profile")
            for upstream in self.upstreams.values():
                refs = upstream.env if isinstance(upstream, StdioSettings) else [upstream.token_env]
                if any(ref.casefold() == self.http.key_env.casefold() for ref in refs):
                    raise ValueError("HTTP signing key cannot be shared with upstreams")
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
            from sentry.mcp.resources import validate_uri
            for upstream, uris in profile.resource_uris.items():
                if upstream not in self.upstreams or not uris or len(uris) != len(set(uris)):
                    raise ValueError("invalid resource scope")
                for uri in uris:
                    validate_uri(uri)
            for repo_name in profile.read_paths:
                if repo_name not in self.repositories:
                    raise ValueError(f"profile {name!r} references unknown repository {repo_name!r}")
            for tool_id in [*profile.allow, *profile.tool_limits]:
                if re.fullmatch(r"mcp\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", tool_id):
                    if tool_id.split(".")[1] not in self.upstreams:
                        raise ValueError("unknown MCP upstream")
                    continue
                if not re.fullmatch(r"repo\.[A-Za-z0-9_-]+\.(list|read|search)", tool_id):
                    raise ValueError("unsupported tool grant")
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


__all__ = ["ProfileSettings", "RepositorySettings", "RuntimeConfig", "load_config",
           "StdioSettings", "HttpSettings", "HttpServerSettings", "validate_destination"]
