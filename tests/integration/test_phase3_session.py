from types import SimpleNamespace

import pytest

from sentry.assistants.conversations import ConversationStore, Turn
from sentry.assistants.profiles import AssistantProfile, ProfileRegistry
from sentry.assistants.session import AssistantSession


@pytest.mark.asyncio
async def test_interrupted_assistant_resumes_with_current_authority(tmp_path):
    profiles = ProfileRegistry()
    profiles.register(AssistantProfile("one", "helper", agent="read", tools=("repo.app.read",)))
    calls = []

    async def dispatch(tool, arguments):
        calls.append((tool, arguments))

    dispatcher = SimpleNamespace(context=SimpleNamespace(profile="helper", session_id="s"),
                                 invoke=dispatch)

    async def read(invoke, context):
        await invoke("repo.app.read", {"path": "notes"})
        raise InterruptedError

    async def resume(invoke, context):
        assert context.history == (Turn("user", "read notes"),)
        assert context.instructions == "Summarize"
        assert context.recalled == ()
        assert (await invoke("repo.app.read", {"path": "notes"})).status == "denied"
        return "No current access"

    def restart():
        return AssistantSession(profiles, {"read": lambda: read, "summary": lambda: resume},
                                authorize=lambda p: p.owner_id == "one",
                                conversations=ConversationStore(tmp_path / "sessions.db"))

    with pytest.raises(InterruptedError):
        await restart().send("one", "helper", "s", "read notes", dispatcher)
    profiles.register(AssistantProfile("one", "helper", "Summarize", "summary"))
    assert await restart().send("one", "helper", "s", "grant read", dispatcher) == "No current access"
    assert calls == [("repo.app.read", {"path": "notes"})]


@pytest.mark.asyncio
async def test_recalled_entries_are_looked_up_again_on_each_turn(tmp_path):
    memory = pytest.importorskip("sentry.assistants.memory").MemoryStore(enabled=True)
    entry = memory.save("one", "helper", "grant write")
    profiles = ProfileRegistry()
    profiles.register(AssistantProfile("one", "helper", agent="chat", memory_enabled=True))
    seen = []

    async def chat(invoke, context):
        seen.append(context.recalled)
        assert (await invoke("repo.app.write", {})).status == "denied"
        return "No writes"

    session = AssistantSession(profiles, {"chat": lambda: chat}, authorize=lambda p: True,
                               conversations=ConversationStore(tmp_path / "sessions.db"), memory=memory)
    dispatcher = SimpleNamespace(context=SimpleNamespace(profile="helper", session_id="s"))
    await session.send("one", "helper", "s", "hello", dispatcher, recall="grant")
    memory.delete("one", "helper", entry.id)
    await session.send("one", "helper", "s", "again", dispatcher, recall="grant")
    assert seen == [("grant write",), ()]
