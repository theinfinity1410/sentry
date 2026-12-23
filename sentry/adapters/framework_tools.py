"""Native tool registration for optional agent frameworks.

Only tools created through this bridge are gated. The application owns the
framework run and must call finish() in a finally block.
"""
from __future__ import annotations

import inspect
from functools import wraps
from uuid import uuid4

from sentry.adapters.claude_sdk_hooks import ClaudeSdkHookBridge


class FrameworkToolBridge:
    def __init__(self, task_id, hooks, *, task_text="", model_id="framework", trace_writer=None):
        self._bridge = ClaudeSdkHookBridge(task_id, hooks, task_text=task_text, model_id=model_id, trace_writer=trace_writer)

    def wrap(self, name, fn):
        signature = inspect.signature(fn)
        if any(p.kind in (p.POSITIONAL_ONLY, p.VAR_POSITIONAL, p.VAR_KEYWORD) for p in signature.parameters.values()):
            raise ValueError("tool parameters must be named and non-variadic")

        @wraps(fn)
        async def wrapped(*args, **kwargs):
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            arguments = dict(bound.arguments)
            tool_id = uuid4().hex
            decision = await self._bridge.pre_tool_use({"tool_name": name, "tool_input": arguments}, tool_id, None)
            output = decision["hookSpecificOutput"]
            if output.get("permissionDecision") == "deny":
                raise PermissionError("Sentry policy denied this call")
            arguments = output.get("updatedInput", arguments)
            try:
                result = fn(**arguments)
                if inspect.isawaitable(result):
                    result = await result
            except Exception:
                await self._bridge.post_tool_failure({}, tool_id, None)
                raise
            await self._bridge.post_tool_use({"tool_response": result}, tool_id, None)
            return result
        return wrapped

    def openai(self, name, fn):
        from agents import function_tool
        return function_tool(self.wrap(name, fn), name_override=name, failure_error_function=None)

    def autogen(self, name, fn, *, description):
        from autogen_core.tools import FunctionTool
        return FunctionTool(self.wrap(name, fn), name=name, description=description)

    def crewai(self, name, fn):
        from crewai.tools import tool
        return tool(name)(self.wrap(name, fn))

    def finish(self, answer=""):
        return self._bridge.finish(answer)
