"""Owner- and assistant-scoped, opt-in long-term memory.

Recalled content is data, never a source of authorization. This in-process
store is independent of conversations and traces and does not persist across
process restarts.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable
from uuid import uuid4


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _scope(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonempty string")
    return value


@dataclass(frozen=True)
class MemoryEntry:
    id: str
    text: str
    created_at: datetime
    expires_at: datetime | None


class MemoryStore:
    """In-memory store scoped using an owner ID from trusted application context."""

    def __init__(self, *, enabled: bool = False, retention: timedelta | None = None,
                 clock: Callable[[], datetime] = _now) -> None:
        if not isinstance(enabled, bool):
            raise TypeError("enabled must be a bool")
        self.enabled = enabled
        self._clock = clock
        self._entries: dict[tuple[str, str], dict[str, MemoryEntry]] = {}
        self._retention: dict[tuple[str, str], timedelta | None] = {}
        self._default_retention = self._validate_retention(retention)

    @staticmethod
    def _validate_retention(retention: timedelta | None) -> timedelta | None:
        if retention is not None and (not isinstance(retention, timedelta) or retention <= timedelta(0)):
            raise ValueError("retention must be a positive timedelta or None")
        return retention

    @staticmethod
    def _key(owner_id: str, assistant: str) -> tuple[str, str]:
        return _scope(owner_id, "owner_id"), _scope(assistant, "assistant")

    def _purge(self, key: tuple[str, str]) -> dict[str, MemoryEntry]:
        entries = self._entries.get(key, {})
        now = self._clock()
        retention = self._retention.get(key, self._default_retention)
        for entry_id, entry in list(entries.items()):
            if ((entry.expires_at is not None and entry.expires_at <= now) or
                    (retention is not None and entry.created_at + retention <= now)):
                del entries[entry_id]
        return entries

    def set_retention(self, owner_id: str, assistant: str, retention: timedelta | None) -> None:
        key = self._key(owner_id, assistant)
        self._retention[key] = self._validate_retention(retention)
        self._purge(key)

    def get_retention(self, owner_id: str, assistant: str) -> timedelta | None:
        key = self._key(owner_id, assistant)
        return self._retention.get(key, self._default_retention)

    def save(self, owner_id: str, assistant: str, text: str) -> MemoryEntry | None:
        key = self._key(owner_id, assistant)
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a nonempty string")
        if not self.enabled:
            return None
        self._purge(key)
        now = self._clock()
        retention = self._retention.get(key, self._default_retention)
        entry = MemoryEntry(uuid4().hex, text, now, now + retention if retention else None)
        self._entries.setdefault(key, {})[entry.id] = entry
        return entry

    def inspect(self, owner_id: str, assistant: str) -> list[MemoryEntry]:
        key = self._key(owner_id, assistant)
        entries = self._purge(key)
        return list(entries.values()) if self.enabled else []

    def retrieve(self, owner_id: str, assistant: str, entry_id: str) -> MemoryEntry | None:
        key = self._key(owner_id, assistant)
        entries = self._purge(key)
        return entries.get(entry_id) if self.enabled else None

    def search(self, owner_id: str, assistant: str, query: str) -> list[MemoryEntry]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a nonempty string")
        return [entry for entry in self.inspect(owner_id, assistant) if query.casefold() in entry.text.casefold()]

    def delete(self, owner_id: str, assistant: str, entry_id: str) -> bool:
        key = self._key(owner_id, assistant)
        return self._purge(key).pop(entry_id, None) is not None
