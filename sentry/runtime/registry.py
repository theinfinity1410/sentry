"""Explicit registry for trusted, application-provided async agents."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

Agent = Callable[[Callable[..., Awaitable[Any]], str], Awaitable[Any]]
Factory = Callable[[], Agent]


class AgentRegistry:
    """Map stable agent names to trusted zero-argument factories."""

    def __init__(self) -> None:
        self._factories: dict[str, Factory] = {}

    def register(self, name: str, factory: Factory) -> None:
        if not isinstance(name, str) or not name or name.strip() != name:
            raise ValueError("agent name must be a non-empty trimmed string")
        if name in self._factories:
            raise ValueError(f"agent already registered: {name}")
        if not callable(factory):
            raise TypeError("agent factory must be callable")
        self._factories[name] = factory

    async def run(self, name: str, invoke: Callable[..., Awaitable[Any]], task: str) -> Any:
        try:
            factory = self._factories[name]
        except KeyError:
            raise KeyError(f"unknown agent: {name}") from None
        agent = factory()
        if not callable(agent):
            raise TypeError(f"factory for {name!r} did not return an agent callable")
        result = agent(invoke, task)
        if not hasattr(result, "__await__"):
            raise TypeError(f"agent {name!r} did not return an awaitable")
        return await result


__all__ = ["AgentRegistry"]
