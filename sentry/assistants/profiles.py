"""Trusted, owner-scoped assistant profile definitions."""
from __future__ import annotations

from dataclasses import dataclass


def _nonempty(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty string")
    return value


@dataclass(frozen=True)
class AssistantProfile:
    """Configuration supplied by the application, never by conversation text."""

    owner_id: str
    name: str
    instructions: str = ""
    agent: str = ""
    tools: tuple[str, ...] = ()
    memory_enabled: bool = False

    def __post_init__(self) -> None:
        _nonempty(self.owner_id, "owner_id")
        _nonempty(self.name, "name")
        if not isinstance(self.instructions, str) or not isinstance(self.agent, str):
            raise ValueError("instructions and agent must be strings")
        if not isinstance(self.tools, tuple) or any(not isinstance(t, str) or not t.strip() for t in self.tools):
            raise ValueError("tools must be a tuple of nonempty strings")
        if not isinstance(self.memory_enabled, bool):
            raise ValueError("memory_enabled must be a boolean")


class ProfileRegistry:
    """Registry keyed by identity supplied by the trusted application."""

    def __init__(self) -> None:
        self._profiles: dict[tuple[str, str], AssistantProfile] = {}

    def register(self, profile: AssistantProfile) -> None:
        if not isinstance(profile, AssistantProfile):
            raise TypeError("profile must be an AssistantProfile")
        self._profiles[(profile.owner_id, profile.name)] = profile

    def get(self, owner_id: str, name: str) -> AssistantProfile:
        return self._profiles[(_nonempty(owner_id, "owner_id"), _nonempty(name, "name"))]
