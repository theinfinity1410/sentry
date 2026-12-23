"""Opt-in conversation text storage, independent of execution traces.

Owner identity and the resume authorization callback must come from trusted
application code. Stored turns are data and never grant or execute tools.
"""
from __future__ import annotations

import math
import sqlite3
import time
from contextlib import closing
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .profiles import AssistantProfile, _nonempty


@dataclass(frozen=True)
class Turn:
    role: Literal["user", "assistant"]
    text: str

    def __post_init__(self) -> None:
        if self.role not in ("user", "assistant") or not isinstance(self.text, str):
            raise ValueError("turns require a user or assistant role and text")


class ConversationStore:
    """Persist turns in SQLite. Instantiating this store is the opt-in.

    A fresh policy check is mandatory for each resume. The callback receives
    the current profile, not a profile reconstructed from stored text.
    """

    def __init__(self, path: str | Path, *, retention_seconds: float | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        if retention_seconds is not None and (isinstance(retention_seconds, bool) or
                not isinstance(retention_seconds, (int, float)) or
                not math.isfinite(retention_seconds) or retention_seconds < 0):
            raise ValueError("retention_seconds must be a finite nonnegative number or None")
        if not callable(clock):
            raise TypeError("clock must be callable")
        self.path = str(path)
        self.retention_seconds = retention_seconds
        self.clock = clock
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS conversation_turns (
                id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id TEXT NOT NULL,
                profile TEXT NOT NULL, session_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                text TEXT NOT NULL, created_at REAL NOT NULL)""")
            columns = {row[1] for row in db.execute("PRAGMA table_info(conversation_turns)")}
            if "created_at" not in columns:
                # Legacy rows have no timestamp; retain them from migration time.
                db.execute("ALTER TABLE conversation_turns ADD COLUMN created_at REAL")
                db.execute("UPDATE conversation_turns SET created_at = ? WHERE created_at IS NULL", (self.clock(),))
            db.execute("CREATE INDEX IF NOT EXISTS conversation_scope ON conversation_turns (owner_id, profile, session_id, id)")

    def append(self, owner_id: str, profile: str, session_id: str, turn: Turn) -> None:
        scope = (_nonempty(owner_id, "owner_id"), _nonempty(profile, "profile"),
                 _nonempty(session_id, "session_id"))
        if not isinstance(turn, Turn):
            raise TypeError("turn must be a Turn")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO conversation_turns (owner_id, profile, session_id, role, text, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                       (*scope, turn.role, turn.text, self.clock()))

    def purge_expired(self) -> int:
        """Delete expired turns using this store's retention setting."""
        if self.retention_seconds is None:
            return 0
        with closing(sqlite3.connect(self.path)) as db, db:
            cursor = db.execute("DELETE FROM conversation_turns WHERE created_at <= ?",
                                (self.clock() - self.retention_seconds,))
            return cursor.rowcount

    def resume(self, owner_id: str, profile: AssistantProfile, session_id: str, *,
               authorize: Callable[[AssistantProfile], bool], max_turns: int = 20,
               max_chars: int = 16000) -> list[Turn]:
        _nonempty(owner_id, "owner_id")
        _nonempty(session_id, "session_id")
        if not isinstance(profile, AssistantProfile) or profile.owner_id != owner_id:
            raise PermissionError("profile does not belong to owner")
        if not callable(authorize) or authorize(profile) is not True:
            raise PermissionError("resume denied by current policy")
        if type(max_turns) is not int or max_turns < 0 or type(max_chars) is not int or max_chars < 0:
            raise ValueError("context limits must be nonnegative integers")
        with closing(sqlite3.connect(self.path)) as db, db:
            if self.retention_seconds is not None:
                db.execute("DELETE FROM conversation_turns WHERE created_at <= ?",
                           (self.clock() - self.retention_seconds,))
            rows = db.execute("SELECT role, text FROM conversation_turns WHERE owner_id = ? AND profile = ? AND session_id = ? ORDER BY id DESC LIMIT ?",
                              (owner_id, profile.name, session_id, max_turns)).fetchall()
        result: list[Turn] = []
        remaining = max_chars
        for role, text in rows:
            if len(text) > remaining:
                break
            result.append(Turn(role, text))
            remaining -= len(text)
        return list(reversed(result))
