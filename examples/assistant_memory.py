"""Run after T1 integrates profile fields; the owner must come from trusted context."""
from datetime import timedelta

from sentry.assistants.memory import MemoryStore

store = MemoryStore(enabled=True, retention=timedelta(days=30), path="assistant-memory.sqlite")
# Pass profile.owner_id and profile.name only after authenticating the owner,
# and enable the store only when profile.memory_enabled permits it.
entry = store.save("authenticated-owner", "assistant", "Prefers concise answers")
print(store.search("authenticated-owner", "assistant", "concise"))
store.delete("authenticated-owner", "assistant", entry.id)

store.close()

