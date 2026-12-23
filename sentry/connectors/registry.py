"""Explicit registry of trusted repository factories."""
from __future__ import annotations

from sentry.runtime.contracts import Tool
from ._common import Rules
from .local import LocalRepository


class RepositoryRegistry:
    def __init__(self):
        self._factories = {"local": lambda settings, allowed: LocalRepository(settings.root, allowed, settings.exclude)}

    def register(self, kind, factory):
        if kind in self._factories:
            raise ValueError("duplicate repository kind")
        if not callable(factory):
            raise TypeError("factory must be callable")
        self._factories[kind] = factory

    def tools(self, config, profile):
        if any(s.kind not in self._factories for s in config.repositories.values()):
            raise ValueError("unregistered repository kind")
        result = []
        for name, settings in config.repositories.items():
            allowed = profile.read_paths.get(name)
            repo = self._factories[settings.kind](settings, allowed)
            rules = Rules(allowed, settings.exclude)
            for operation in ("list", "read", "search"):
                method = getattr(repo, operation, None)
                if not callable(method):
                    continue
                properties = {"path": {"type": "string"}}
                required = []
                if operation == "read":
                    required.append("path")
                if operation == "search":
                    properties["query"] = {"type": "string", "minLength": 1}
                    required.append("query")
                def authorize(arguments, *, operation=operation, rules=rules):
                    try:
                        return rules.target_allowed(arguments.get("path", "."), operation)
                    except (TypeError, ValueError):
                        return False
                result.append(Tool(id=f"repo.{name}.{operation}", schema={"type": "object", "properties": properties, "required": required, "additionalProperties": False}, invoke=method, authorize=authorize))
        return result
