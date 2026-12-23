import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from sentry.runtime.contracts import RunContext, Tool
from sentry.runtime.dispatcher import Dispatcher


class Journal:
    def __init__(self):
        self.decisions, self.terminals = [], []
        self.fail = False

    def record_decision(self, *args):
        if self.fail:
            raise RuntimeError("secret")
        self.decisions.append(args)

    def finish_call(self, *args):
        self.terminals.append(args)


def setup(tools, **kwargs):
    trace = uuid4()
    context = RunContext(trace, kwargs.pop("root", trace), "p", "s", "t", "v")
    profile = SimpleNamespace(allow=[t.id for t in tools], read_paths=kwargs.pop("read_paths", {}), max_calls=kwargs.pop("max_calls", 5), tool_limits={}, max_cost=kwargs.pop("max_cost", None))
    journal = Journal()
    return Dispatcher(context, profile, tools, journal, **kwargs), journal


def tool(fn, **kwargs):
    return Tool("test.echo", {"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"], "additionalProperties": False}, fn, **kwargs)


@pytest.mark.asyncio
async def test_sync_async_validation_and_safe_errors():
    d, journal = setup([tool(lambda x: x + 1)])
    assert (await d.invoke("test.echo", {"x": 1})).content == 2
    assert (await d.invoke("test.echo", {"x": "secret"})).status == "invalid"
    assert (await d.invoke("secret unknown", {})).reason == "unknown_tool"
    assert journal.decisions[-1][2] == "[unknown]"
    assert len(journal.terminals) == 3
    d.close()
    with pytest.raises(RuntimeError):
        await d.invoke("test.echo", {"x": 1})

    async def fail(x):
        raise ValueError("secret")
    d, _ = setup([tool(fail)])
    assert (await d.invoke("test.echo", {"x": 1})).reason == "tool_error"
    d.close()


@pytest.mark.asyncio
async def test_atomic_budget_storage_timeout_and_cancellation():
    calls = []
    async def slow(x):
        calls.append(x)
        await asyncio.sleep(1)
    d, journal = setup([tool(slow)], max_calls=1, timeout=.01)
    results = await asyncio.gather(d.invoke("test.echo", {"x": 1}), d.invoke("test.echo", {"x": 2}))
    assert {r.reason for r in results} == {"timeout", "call_limit"}
    assert len(calls) == 1
    d.close()
    d, journal = setup([tool(slow)], max_calls=1)
    journal.fail = True
    assert (await d.invoke("test.echo", {"x": 3})).reason == "storage_failure"
    assert calls == [1]
    journal.fail = False
    task = asyncio.create_task(d.invoke("test.echo", {"x": 4}))
    await asyncio.sleep(.01)
    task.cancel()
    assert (await task).status == "cancelled"
    assert journal.terminals[-1][-2:] == ("cancelled", "cancelled")
    d.close()


@pytest.mark.asyncio
async def test_cost_scope_and_write_fail_closed():
    d, _ = setup([tool(lambda x: x)], max_cost=1)
    assert (await d.invoke("test.echo", {"x": 1})).reason == "unknown_cost"
    d.close()
    t = Tool("repo.app.read", {"type": "object"}, lambda path: path)
    d, _ = setup([t], read_paths={"app": ["notes/**"]})
    d.profile.read_paths.clear()
    assert (await d.invoke(t.id, {"path": "../secret"})).reason == "scope_denied"
    assert (await d.invoke(t.id, {"path": "src/a"})).reason == "scope_denied"
    assert (await d.invoke(t.id, {"path": "notes/a"})).status == "ok"
    d.close()
    d, _ = setup([tool(lambda x: x, effect="write")])
    assert (await d.invoke("test.echo", {"x": 1})).reason == "write_forbidden"
    d.close()

@pytest.mark.asyncio
async def test_root_accounting_and_isolation():
    root = uuid4()
    t = tool(lambda x: x)
    first, _ = setup([t], root=root, max_calls=1)
    sibling, _ = setup([t], root=root, max_calls=1)
    other, _ = setup([t], max_calls=1)
    assert (await first.invoke(t.id, {"x": 1})).status == "ok"
    assert (await sibling.invoke(t.id, {"x": 2})).reason == "call_limit"
    assert (await other.invoke(t.id, {"x": 3})).status == "ok"
    first.close()
    assert (await sibling.invoke(t.id, {"x": 4})).reason == "call_limit"
    sibling.close()
    other.close()


@pytest.mark.asyncio
async def test_different_tools_compete_for_one_attempt_and_snapshot_schemas():
    seen = []
    schema = {"type": "object", "additionalProperties": False}
    tools = [Tool(name, schema, lambda: seen.append(True)) for name in ("app.a", "app.b")]
    d, journal = setup(tools, max_calls=1)
    schema["additionalProperties"] = True
    assert (await d.invoke("app.a", {"surprise": 1})).status == "invalid"
    results = await asyncio.gather(*(d.invoke(t.id, {}) for t in tools))
    assert sorted(r.status for r in results) == ["denied", "ok"]
    assert seen == [True]
    assert len(journal.decisions) == len(journal.terminals) == 3
    d.close()


@pytest.mark.asyncio
async def test_invalid_result_is_never_returned():
    d, _ = setup([tool(lambda x: {"bad": object()})])
    result = await d.invoke("test.echo", {"x": 1})
    assert result.status == "error" and result.content is None
    d.close()
