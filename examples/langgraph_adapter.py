"""Run the policy and tool nodes in a local LangGraph graph."""
from sentry.adapters.langgraph import LangGraphAdapter
from sentry.adapters.noop_hooks import NoOpHooks

adapter = LangGraphAdapter(tools={"echo": lambda text: text}, task_text="hello")
result = adapter.run("example", hooks=NoOpHooks())
print(result.text)
