import pytest

from sentry.runtime.registry import AgentRegistry


@pytest.mark.asyncio
async def test_run_custom_async_agent() -> None:
    registry = AgentRegistry()

    def factory():
        async def agent(invoke, task):
            return await invoke(task)
        return agent

    registry.register("echo", factory)
    assert await registry.run("echo", lambda value: _resolved(value.upper()), "hello") == "HELLO"


async def _resolved(value):
    return value


def test_duplicate_agent_id_rejected() -> None:
    registry = AgentRegistry()
    registry.register("agent", lambda: None)
    with pytest.raises(ValueError, match="already registered"):
        registry.register("agent", lambda: None)


@pytest.mark.asyncio
async def test_unknown_agent_fails_before_tool_invocation() -> None:
    registry = AgentRegistry()
    calls = []
    with pytest.raises(KeyError, match="unknown agent"):
        await registry.run("missing", lambda *_: calls.append("called"), "task")
    assert calls == []
