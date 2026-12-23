"""Owner- and assistant-scoped opt-in memory. Recalled text is never authority."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from threading import RLock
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
    """Memory scoped by a trusted owner ID. Optional SQLite path survives restarts.

    Each operation is transactional, including expiry and retention changes. A
    disabled store does not open or create its backing database.
    """

    def __init__(self, *, enabled: bool = False, retention: timedelta | None = None,
                 clock: Callable[[], datetime] = _now, path: str | Path | None = None) -> None:
        if not isinstance(enabled, bool):
            raise TypeError("enabled must be a bool")
        self.enabled = enabled
        self._clock = clock
        self._path = str(path) if path is not None else ":memory:"
        self._default_retention = self._validate_retention(retention)
        self._pending_retention: dict[tuple[str, str], timedelta | None] = {}
        self._connection: sqlite3.Connection | None = None
        self._lock = RLock()

    @staticmethod
    def _validate_retention(retention: timedelta | None) -> timedelta | None:
        if retention is not None and (not isinstance(retention, timedelta) or retention <= timedelta(0)):
            raise ValueError("retention must be a positive timedelta or None")
        return retention

    @staticmethod
    def _key(owner_id: str, assistant: str) -> tuple[str, str]:
        return _scope(owner_id, "owner_id"), _scope(assistant, "assistant")

    @contextmanager
    def _transaction(self):
        with self._lock:
            if self._connection is None:
                db = sqlite3.connect(self._path, timeout=30, isolation_level=None, check_same_thread=False)
                db.execute("CREATE TABLE IF NOT EXISTS memories (owner TEXT NOT NULL, assistant TEXT NOT NULL, id TEXT NOT NULL, text TEXT NOT NULL, created TEXT NOT NULL, expires TEXT, PRIMARY KEY (owner, assistant, id))")
                db.execute("CREATE TABLE IF NOT EXISTS retention (owner TEXT NOT NULL, assistant TEXT NOT NULL, seconds REAL, PRIMARY KEY (owner, assistant))")
                self._connection = db
            db = self._connection
            db.execute("BEGIN IMMEDIATE")
            try:
                for key, retention in self._pending_retention.items():
                    self._set_retention(db, key, retention)
                self._pending_retention.clear()
                yield db
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    def _retention_for(self, db, key):
        row = db.execute("SELECT seconds FROM retention WHERE owner=? AND assistant=?", key).fetchone()
        return self._default_retention if row is None else (None if row[0] is None else timedelta(seconds=row[0]))

    def _purge(self, db, key):
        now = self._clock()
        retention = self._retention_for(db, key)
        rows = db.execute("SELECT id, created, expires FROM memories WHERE owner=? AND assistant=?", key).fetchall()
        for entry_id, created, expires in rows:
            created_at = datetime.fromisoformat(created)
            if ((expires is not None and datetime.fromisoformat(expires) <= now) or
                    (retention is not None and created_at + retention <= now)):
                db.execute("DELETE FROM memories WHERE owner=? AND assistant=? AND id=?", (*key, entry_id))

    def _set_retention(self, db, key, retention):
        # Purge under the old policy before a relaxation can take effect.
        self._purge(db, key)
        db.execute("INSERT OR REPLACE INTO retention VALUES (?, ?, ?)",
                   (*key, None if retention is None else retention.total_seconds()))
        self._purge(db, key)

    def set_retention(self, owner_id: str, assistant: str, retention: timedelta | None) -> None:
        key = self._key(owner_id, assistant)
        retention = self._validate_retention(retention)
        with self._lock:
            if not self.enabled:
                self._pending_retention[key] = retention
                return
            with self._transaction() as db:
                self._set_retention(db, key, retention)

    def get_retention(self, owner_id: str, assistant: str) -> timedelta | None:
        key = self._key(owner_id, assistant)
        with self._lock:
            if not self.enabled:
                return self._pending_retention.get(key, self._default_retention)
            with self._transaction() as db:
                self._purge(db, key)
                return self._retention_for(db, key)

    def save(self, owner_id: str, assistant: str, text: str) -> MemoryEntry | None:
        key = self._key(owner_id, assistant)
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a nonempty string")
        if not self.enabled:
            return None
        with self._transaction() as db:
            self._purge(db, key)
            now = self._clock()
            retention = self._retention_for(db, key)
            entry = MemoryEntry(uuid4().hex, text, now, now + retention if retention else None)
            db.execute("INSERT INTO memories VALUES (?, ?, ?, ?, ?, ?)",
                       (*key, entry.id, text, now.isoformat(), entry.expires_at.isoformat() if entry.expires_at else None))
            return entry

    def inspect(self, owner_id: str, assistant: str) -> list[MemoryEntry]:
        key = self._key(owner_id, assistant)
        if not self.enabled:
            return []
        with self._transaction() as db:
            self._purge(db, key)
            rows = db.execute("SELECT id, text, created, expires FROM memories WHERE owner=? AND assistant=? ORDER BY rowid", key).fetchall()
            return [MemoryEntry(i, text, datetime.fromisoformat(created), datetime.fromisoformat(expires) if expires else None) for i, text, created, expires in rows]

    def retrieve(self, owner_id: str, assistant: str, entry_id: str) -> MemoryEntry | None:
        return next((entry for entry in self.inspect(owner_id, assistant) if entry.id == entry_id), None)

    def search(self, owner_id: str, assistant: str, query: str) -> list[MemoryEntry]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a nonempty string")
        return [entry for entry in self.inspect(owner_id, assistant) if query.casefold() in entry.text.casefold()]

    def delete(self, owner_id: str, assistant: str, entry_id: str) -> bool:
        key = self._key(owner_id, assistant)
        if not self.enabled:
            return False
        with self._transaction() as db:
            self._purge(db, key)
            return db.execute("DELETE FROM memories WHERE owner=? AND assistant=? AND id=?", (*key, entry_id)).rowcount > 0

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

