import pytest

from sentry.assistants.conversations import ConversationStore, Turn
from sentry.assistants.profiles import AssistantProfile, ProfileRegistry


def test_profiles_are_owner_scoped_and_validate_identity():
    registry = ProfileRegistry()
    alice = AssistantProfile("alice", "helper")
    bob = AssistantProfile("bob", "helper", memory_enabled=True)
    registry.register(alice)
    registry.register(bob)
    assert registry.get("alice", "helper") == alice
    assert registry.get("bob", "helper") == bob
    assert not alice.memory_enabled
    for value in ("", "  ", None):
        with pytest.raises(ValueError):
            AssistantProfile(value, "helper")
        with pytest.raises(ValueError):
            AssistantProfile("alice", value)


def test_restart_isolation_policy_and_no_replay(tmp_path):
    path = tmp_path / "conversations.sqlite"
    store = ConversationStore(path)
    store.append("alice", "helper", "session", Turn("user", "Read notes"))
    store.append("alice", "helper", "session", Turn("assistant", "Read complete"))
    store.append("bob", "helper", "session", Turn("user", "Private"))
    with pytest.raises(ValueError):
        Turn("tool", "do something")
    del store
    actions = []
    current = AssistantProfile("alice", "helper", tools=())
    restored = ConversationStore(path).resume("alice", current, "session", authorize=lambda p: p.tools == ())
    assert restored == [Turn("user", "Read notes"), Turn("assistant", "Read complete")]
    assert actions == []
    with pytest.raises(PermissionError):
        ConversationStore(path).resume("bob", current, "session", authorize=lambda p: True)
    with pytest.raises(PermissionError):
        ConversationStore(path).resume("alice", current, "session", authorize=lambda p: False)


def test_context_is_bounded_and_scoped(tmp_path):
    store = ConversationStore(tmp_path / "turns.sqlite")
    profile = AssistantProfile("a", "p")
    for text in ("old", "middle", "new"):
        store.append("a", "p", "s", Turn("user", text))
    store.append("a", "p", "other", Turn("user", "hidden"))
    resume = lambda **kw: store.resume("a", profile, "s", authorize=lambda p: True, **kw)
    assert resume(max_turns=2) == [Turn("user", "middle"), Turn("user", "new")]
    assert resume(max_chars=3) == [Turn("user", "new")]
    assert resume(max_turns=0) == []
    with pytest.raises(ValueError):
        resume(max_chars=-1)


def test_retention_migration_and_purge(tmp_path):
    import sqlite3
    from contextlib import closing

    path = tmp_path / "legacy.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE conversation_turns (id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id TEXT NOT NULL, profile TEXT NOT NULL, session_id TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL)")
        db.execute("INSERT INTO conversation_turns (owner_id, profile, session_id, role, text) VALUES ('a', 'p', 's', 'user', 'legacy')")
    now = [100.0]
    store = ConversationStore(path, retention_seconds=10, clock=lambda: now[0])
    profile = AssistantProfile("a", "p")
    now[0] = 109
    store.append("a", "p", "s", Turn("user", "new"))
    now[0] = 110
    assert store.resume("a", profile, "s", authorize=lambda p: True) == [Turn("user", "new")]
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT text FROM conversation_turns").fetchall() == [("new",)]
    now[0] = 119
    assert store.purge_expired() == 1
    assert store.purge_expired() == 0
    assert ConversationStore(path).resume("a", profile, "s", authorize=lambda p: True) == []


@pytest.mark.asyncio
async def test_interrupted_turn_resume_rechecks_narrower_grants(tmp_path):
    from types import SimpleNamespace
    from uuid import uuid4
    from sentry.runtime.contracts import RunContext, Tool
    from sentry.runtime.dispatcher import Dispatcher

    class Journal:
        def record_decision(self, *args): pass
        def finish_call(self, *args): pass

    calls = []
    tool = Tool("app.read", {"type": "object"}, lambda: calls.append("read"))
    def dispatcher(allowed):
        trace = uuid4()
        context = RunContext(trace, trace, "helper", "s", "t", "v")
        return Dispatcher(context, SimpleNamespace(allow=allowed, read_paths={}, max_calls=5, tool_limits={}, max_cost=None), [tool], Journal())

    path = tmp_path / "interrupted.sqlite"
    store = ConversationStore(path)
    store.append("alice", "helper", "s", Turn("user", "Read the file"))
    before = dispatcher(["app.read"])
    assert (await before.invoke("app.read", {})).status == "ok"
    before.close()  # Interrupted before an assistant turn was persisted.
    current = AssistantProfile("alice", "helper", tools=())
    restored = ConversationStore(path).resume("alice", current, "s", authorize=lambda p: p.tools == ())
    assert restored == [Turn("user", "Read the file")]
    assert calls == ["read"]
    after = dispatcher(list(current.tools))
    assert (await after.invoke("app.read", {})).reason == "not_allowed"
    after.close()
    assert calls == ["read"]
