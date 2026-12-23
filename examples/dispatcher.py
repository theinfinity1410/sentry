"""Minimal dispatcher example with a deliberately in-memory journal."""
import asyncio
from types import SimpleNamespace
from uuid import uuid4

from sentry.runtime.contracts import RunContext, Tool
from sentry.runtime.dispatcher import Dispatcher


class Journal:
    def record_decision(self, *args):
        print("decision:", args[-2:])

    def finish_call(self, *args):
        print("outcome:", args[-2:])


async def main():
    trace = uuid4()
    context = RunContext(trace, trace, "demo", "session", "task-id", "v1")
    profile = SimpleNamespace(allow=["demo.echo"], read_paths={}, max_calls=2, tool_limits={}, max_cost=None)
    tool = Tool("demo.echo", {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}, lambda text: text)
    dispatcher = Dispatcher(context, profile, [tool], Journal())
    try:
        print(await dispatcher.invoke("demo.echo", {"text": "hello"}))
    finally:
        dispatcher.close()


if __name__ == "__main__":
    asyncio.run(main())
