import asyncio
import pytest
from sentry.adapters.base import HookDecision
from sentry.adapters.framework_tools import FrameworkToolBridge
from sentry.adapters.noop_hooks import NoOpHooks

class Hooks(NoOpHooks):
    def __init__(self, allow=True):
        self.allow, self.calls, self.results, self.finals = allow, [], [], []
    def on_tool_call(self, call):
        self.calls.append(call)
        return HookDecision(allow=self.allow)
    def on_tool_result(self, call, result):
        self.results.append(result)
    def on_final_answer(self, trace, verdict):
        self.finals.append(trace)

@pytest.mark.parametrize("framework", ["openai", "autogen", "crewai"])
def test_native_registered_tools(framework):
    if framework == "openai":
        pytest.importorskip("agents")
    elif framework == "autogen":
        pytest.importorskip("autogen_core")
    else:
        pytest.importorskip("crewai")
    async def run():
        effects = []
        def echo(text: str) -> str:
            """Echo the given text."""
            effects.append(text)
            return text
        for allow in (True, False):
            hooks = Hooks(allow)
            bridge = FrameworkToolBridge(framework, hooks)
            if framework == "openai":
                from agents.tool_context import ToolContext
                tool = bridge.openai("echo", echo)
                async def call():
                    context = ToolContext(context=None, tool_name="echo", tool_call_id="id", tool_arguments='{"text":"hello"}')
                    return await tool.on_invoke_tool(context, '{"text":"hello"}')
            elif framework == "autogen":
                from autogen_core import CancellationToken
                tool = bridge.autogen("echo", echo, description="Echo the given text")
                async def call():
                    return await tool.run_json({"text": "hello"}, CancellationToken())
            else:
                tool = bridge.crewai("echo", echo)
                async def call():
                    return await tool.arun(text="hello")
            if allow:
                assert await call() == "hello"
            else:
                with pytest.raises(PermissionError):
                    await call()
            trace = bridge.finish()
            assert len(hooks.calls) == len(hooks.finals) == 1
            assert len(hooks.results) == int(allow)
            assert len(trace.events) == 2 + int(allow)
        assert effects == ["hello"]
    asyncio.run(run())


@pytest.mark.parametrize("framework", ["openai", "autogen", "crewai"])
def test_native_error_and_budget(framework):
    modules = {"openai": "agents", "autogen": "autogen_core", "crewai": "crewai"}
    pytest.importorskip(modules[framework])
    from sentry.adapters.budget_hooks import BudgetedHooks
    from sentry.core.budget import BudgetManager, BudgetSpec

    async def run():
        calls = []
        def tool_fn(text: str) -> str:
            """Exercise tool errors."""
            calls.append(text)
            if text == "bad":
                raise ValueError("secret error")
            return text
        hooks = Hooks()
        budget = BudgetedHooks(BudgetManager(BudgetSpec(max_calls=2)), inner=hooks)
        bridge = FrameworkToolBridge(framework, budget)
        if framework == "openai":
            from agents.tool_context import ToolContext
            import json
            native = bridge.openai("echo", tool_fn)
            async def call(text):
                args = json.dumps({"text": text})
                return await native.on_invoke_tool(ToolContext(context=None, tool_name="echo", tool_call_id="id", tool_arguments=args), args)
        elif framework == "autogen":
            from autogen_core import CancellationToken
            native = bridge.autogen("echo", tool_fn, description="Exercise errors")
            async def call(text):
                return await native.run_json({"text": text}, CancellationToken())
        else:
            native = bridge.crewai("echo", tool_fn)
            async def call(text):
                return await native.arun(text=text)
        assert await call("ok") == "ok"
        with pytest.raises(ValueError):
            await call("bad")
        with pytest.raises(PermissionError):
            await call("over-budget")
        trace = bridge.finish("done")
        assert calls == ["ok", "bad"]
        assert len(hooks.results) == 2 and hooks.results[1].is_error
        assert hooks.results[1].error == "[omitted]"
        assert budget.denied_calls == 1
        assert trace.final_answer == "done" and len(hooks.finals) == 1
    asyncio.run(run())
