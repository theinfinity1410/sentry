from types import SimpleNamespace

import pytest

from sentry.adapters.base import HookDecision
from sentry.adapters.claude_sdk import ClaudeSdkAdapter
from sentry.adapters.langgraph import LangGraphAdapter
from sentry.adapters.rawloop import RawLoopAdapter
from sentry.core.events import canonical_args_hash


class Rewrite:
    def __init__(self, valid=True):
        self.valid = valid

    def on_tool_call(self, call):
        args = {"text": "safe"}
        return HookDecision(rewrite_args=args, extra={"args_hash": canonical_args_hash(args)})

    def validate_rewrite(self, call, args):
        return self.valid and args == {"text": "safe"}

    def on_tool_result(self, call, result):
        pass

    def on_final_answer(self, trace, verdict):
        pass


@pytest.mark.parametrize("kind", ["raw", "graph", "claude"])
@pytest.mark.parametrize("valid", [True, False])
def test_rewrite_is_revalidated_and_invoked_once(kind, valid):
    if kind == "graph":
        pytest.importorskip("langgraph.graph")
    seen = []
    tools = {"echo": lambda **args: seen.append(args)}
    if kind == "claude":
        client = SimpleNamespace(query=lambda *a, **k: [SimpleNamespace(kind="tool_use", name="echo", input={"text": "secret"})])
        adapter = ClaudeSdkAdapter(client=client, tools=tools, task_text="secret")
    else:
        adapter = (RawLoopAdapter if kind == "raw" else LangGraphAdapter)(tools=tools, task_text="secret")
    adapter.run("task", hooks=Rewrite(valid))
    assert seen == ([{"text": "safe"}] if valid else [])


def test_persistence_omits_sensitive_payloads():
    class Writer:
        def __init__(self):
            self.events = []
        def append(self, event):
            self.events.append(event.model_dump_json())
    writer = Writer()
    adapter = RawLoopAdapter(tools={"echo": lambda **kw: {"nested": "secret"}}, trace_writer=writer, task_text="secret")
    hooks = Rewrite()
    adapter.run("task", hooks=hooks)
    assert all("secret" not in event for event in writer.events)
    assert any("[omitted]" in event for event in writer.events)
