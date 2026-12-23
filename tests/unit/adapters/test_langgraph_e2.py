"""E2 checks against a real LangGraph state graph."""
import pytest
pytest.importorskip("langgraph.graph")

from sentry.adapters.base import HookDecision
from sentry.adapters.langgraph import LangGraphAdapter
from sentry.adapters.noop_hooks import NoOpHooks


class Hooks(NoOpHooks):
    def __init__(self, allow=True):
        self.allow = allow
        self.finals = []
        self.results = []

    def on_tool_call(self, call):
        return HookDecision(allow=self.allow)

    def on_tool_result(self, call, result):
        self.results.append(result)

    def on_final_answer(self, trace, verdict):
        self.finals.append(trace)


def test_real_graph_policy_and_execution(monkeypatch):
    from langgraph.graph import StateGraph
    nodes = []
    original = StateGraph.add_node

    def capture(self, node, *args, **kwargs):
        nodes.append(node)
        return original(self, node, *args, **kwargs)

    monkeypatch.setattr(StateGraph, "add_node", capture)
    calls = []
    adapter = LangGraphAdapter(tools={"tool": lambda text: calls.append(text) or text})
    hooks = Hooks()
    result = adapter.run("allowed", hooks=hooks)
    assert nodes == ["policy", "execute", "finish"]
    assert calls == ["demo"]
    assert len(hooks.results) == len(hooks.finals) == 1
    assert [event.kind for event in result.trace.events] == ["model_message", "tool_call", "tool_result", "model_message"]
    hooks = Hooks(False)
    result = adapter.run("denied", hooks=hooks)
    assert calls == ["demo"]
    assert len(hooks.finals) == 1
    assert result.text == ""


def test_graph_finalizes_when_execution_is_cancelled():
    class Cancelled(BaseException):
        pass

    def cancel(text):
        raise Cancelled()

    hooks = Hooks()
    with pytest.raises(Cancelled):
        LangGraphAdapter(tools={"tool": cancel}).run("cancel", hooks=hooks)
    assert len(hooks.finals) == 1
