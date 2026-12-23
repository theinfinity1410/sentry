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
from concurrent.futures import ThreadPoolExecutor


def test_sqlite_reopen_retention_and_no_disabled_file(tmp_path):
    path = tmp_path / "memory.sqlite"
    now = [datetime(2025, 1, 1, tzinfo=timezone.utc)]
    store = MemoryStore(path=path, clock=lambda: now[0])
    assert store.save("alice", "helper", "ignored") is None
    assert not path.exists()
    store.enabled = True
    store.set_retention("alice", "helper", timedelta(days=1))
    entry = store.save("alice", "helper", "durable")
    store.close()
    store = MemoryStore(path=path, enabled=True, clock=lambda: now[0])
    assert store.retrieve("alice", "helper", entry.id) == entry
    assert store.get_retention("alice", "helper") == timedelta(days=1)
    now[0] += timedelta(days=1)
    store.set_retention("alice", "helper", None)
    assert store.retrieve("alice", "helper", entry.id) is None
    store.close()
    assert MemoryStore(path=path, enabled=True, clock=lambda: now[0]).search("alice", "helper", "durable") == []


def test_sqlite_concurrent_stores(tmp_path):
    path = tmp_path / "memory.sqlite"
    stores = [MemoryStore(path=path, enabled=True) for _ in range(4)]
    def save(i):
        return stores[i % len(stores)].save("alice", "helper", str(i))
    with ThreadPoolExecutor(max_workers=8) as executor:
        entries = list(executor.map(save, range(40)))
    assert len(stores[0].inspect("alice", "helper")) == 40
    assert stores[1].delete("alice", "helper", entries[0].id)
    assert stores[2].retrieve("alice", "helper", entries[0].id) is None
    for store in stores:
        store.close()
