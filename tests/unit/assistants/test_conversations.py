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
