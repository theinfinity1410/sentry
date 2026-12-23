from datetime import datetime, timedelta, timezone

import pytest

from sentry.assistants.memory import MemoryStore


def test_disabled_and_scoped_access():
    store = MemoryStore()
    assert store.save("alice", "helper", "secret") is None
    assert store.inspect("alice", "helper") == []
    store.enabled = True
    entry = store.save("alice", "helper", "secret")
    assert store.retrieve("bob", "helper", entry.id) is None
    assert store.retrieve("alice", "other", entry.id) is None
    assert store.search("bob", "helper", "secret") == []
    assert not store.delete("bob", "helper", entry.id)
    assert store.delete("alice", "helper", entry.id)
    assert store.retrieve("alice", "helper", entry.id) is None
    assert store.search("alice", "helper", "secret") == []


def test_expiry_and_retention_changes():
    now = [datetime(2025, 1, 1, tzinfo=timezone.utc)]
    store = MemoryStore(enabled=True, clock=lambda: now[0])
    entry = store.save("alice", "helper", "remember")
    store.set_retention("alice", "helper", timedelta(days=1))
    now[0] += timedelta(days=1)
    assert store.retrieve("alice", "helper", entry.id) is None
    store.set_retention("alice", "helper", None)
    assert store.search("alice", "helper", "remember") == []
    assert store.inspect("alice", "helper") == []


@pytest.mark.parametrize("owner,assistant", [("", "a"), ("a", " "), (None, "a")])
def test_invalid_scope(owner, assistant):
    with pytest.raises(ValueError):
        MemoryStore().inspect(owner, assistant)
