"""Native Claude hooks run before the provider's tool and observe its result."""
import asyncio
import pytest
pytest.importorskip("claude_agent_sdk")
from sentry.adapters.base import HookDecision
from sentry.adapters.claude_sdk_hooks import ClaudeSdkHookBridge
from sentry.adapters.noop_hooks import NoOpHooks


class Hooks(NoOpHooks):
    def __init__(self, allow):
        self.allow = allow
        self.results = []
        self.finals = []
    def on_tool_call(self, call):
        return HookDecision(allow=self.allow)
    def on_tool_result(self, call, result):
        self.results.append(result)
    def on_final_answer(self, trace, verdict):
        self.finals.append(trace)


def test_native_matchers_block_and_observe():
    async def run():
        effects = []
        for allow in (False, True):
            hooks = Hooks(allow)
            bridge = ClaudeSdkHookBridge("test", hooks)
            matchers = bridge.matchers()
            data = {"tool_name": "test", "tool_input": {"text": "value"}}
            response = await matchers["PreToolUse"][0].hooks[0](data, "id", None)
            if response["hookSpecificOutput"].get("permissionDecision") != "deny":
                effects.append("value")
                await matchers["PostToolUse"][0].hooks[0]({"tool_response": "ok"}, "id", None)
            trace = bridge.finish()
            assert len(hooks.finals) == 1
            assert len(hooks.results) == int(allow)
            assert len(trace.events) == 2 + int(allow)
        assert effects == ["value"]
    asyncio.run(run())


def test_cancellation_finalizes_once():
    hooks = Hooks(True)
    bridge = ClaudeSdkHookBridge("cancel", hooks)
    try:
        raise KeyboardInterrupt()
    except KeyboardInterrupt:
        pass
    finally:
        bridge.finish()
    assert len(hooks.finals) == 1
    with pytest.raises(RuntimeError):
        bridge.finish()


def test_rewrite_failure_and_closed_bridge():
    class Rewrite(Hooks):
        def on_tool_call(self, call):
            return HookDecision(rewrite_args={"text": "safe"})
        def validate_rewrite(self, call, args):
            return args == {"text": "safe"}
    async def run():
        hooks = Rewrite(True)
        bridge = ClaudeSdkHookBridge("rewrite", hooks)
        data = {"tool_name": "echo", "tool_input": {"text": "unsafe"}}
        result = await bridge.pre_tool_use(data, "id", None)
        assert result["hookSpecificOutput"]["updatedInput"] == {"text": "safe"}
        await bridge.post_tool_failure({"error": "secret"}, "id", None)
        assert hooks.results[0].is_error and hooks.results[0].error == "[omitted]"
        bridge.finish()
        result = await bridge.pre_tool_use(data, "new", None)
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
    asyncio.run(run())
