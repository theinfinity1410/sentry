"""Native Claude Agent SDK hooks for provider-managed tools.

Create one bridge per run, install its matchers on ClaudeAgentOptions, and
call finish in a finally block. This bridge never invokes a provider tool.
"""
from __future__ import annotations

from uuid import uuid4
from sentry.adapters.base import approved_arguments, safe_event
from sentry.core.events import ModelMessage, ToolCall, ToolResult, Trace, canonical_args_hash, now_timestamp


class ClaudeSdkHookBridge:
    def __init__(self, task_id, hooks, *, task_text="", model_id="claude-agent-sdk", trace_writer=None):
        self.task_id, self.hooks, self.model_id = task_id, hooks, model_id
        self.writer = trace_writer
        self.trace_id, self.start = uuid4(), now_timestamp()
        self.events, self.pending, self.seen = [], {}, set()
        self.finished = False
        self.user = ModelMessage(msg_id=uuid4(), trace_id=self.trace_id, seq=0, role="user", content=task_text,
                                 model_id=model_id, response_id=f"req_{self.trace_id.hex[:8]}", ts=self.start)
        self._emit(self.user)

    def _emit(self, event):
        self.events.append(event)
        if self.writer is not None:
            self.writer.append(event if getattr(self.writer, "trusted_deterministic_fixture", False) is True else safe_event(event))

    def matchers(self):
        from claude_agent_sdk import HookMatcher
        return {"PreToolUse": [HookMatcher(hooks=[self.pre_tool_use], on_failure="block")],
                "PostToolUse": [HookMatcher(hooks=[self.post_tool_use])],
                "PostToolUseFailure": [HookMatcher(hooks=[self.post_tool_failure])]}

    async def pre_tool_use(self, data, tool_use_id, context):
        if self.finished:
            return self._deny()
        args = data.get("tool_input")
        if (not isinstance(args, dict) or not isinstance(tool_use_id, str)
                or not tool_use_id or tool_use_id in self.seen):
            return self._deny()
        self.seen.add(tool_use_id)
        name = data.get("tool_name")
        if not isinstance(name, str) or not name:
            return self._deny()
        try:
            call = ToolCall(call_id=uuid4(), tool=name, args=args, trace_id=self.trace_id, seq=len(self.events),
                            ts=now_timestamp(), parent_msg_id=self.user.msg_id, args_hash=canonical_args_hash(args))
            self._emit(call)
            approved = approved_arguments(self.hooks, call, self.hooks.on_tool_call(call))
        except Exception:
            return self._deny()
        if approved is None:
            return self._deny()
        self.pending[tool_use_id] = call
        output = {"hookEventName": "PreToolUse"}
        if approved != args:
            output["updatedInput"] = approved
        return {"hookSpecificOutput": output}

    @staticmethod
    def _deny():
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "Sentry policy denied this call"}}

    async def post_tool_use(self, data, tool_use_id, context):
        return self._post(data, tool_use_id, False)

    async def post_tool_failure(self, data, tool_use_id, context):
        return self._post(data, tool_use_id, True)

    def _post(self, data, tool_use_id, is_error):
        if self.finished:
            return {}
        call = self.pending.pop(tool_use_id, None)
        if call is not None:
            result = ToolResult(call_id=call.call_id, tool=call.tool, result=None if is_error else data.get("tool_response"),
                                is_error=is_error, error="[omitted]" if is_error else None, latency_ms=0.0,
                                trace_id=self.trace_id, seq=len(self.events), ts=now_timestamp())
            self._emit(result)
            self.hooks.on_tool_result(call, result)
        return {}

    def finish(self, answer=""):
        if self.finished:
            raise RuntimeError("bridge already finalized")
        self.finished = True
        self.pending.clear()
        if answer:
            self._emit(ModelMessage(msg_id=uuid4(), trace_id=self.trace_id, seq=len(self.events), role="assistant", content=answer,
                                    model_id=self.model_id, response_id=f"req_{self.trace_id.hex[:8]}.final", ts=now_timestamp()))
        trace = Trace(trace_id=self.trace_id, task_id=self.task_id, model_id=self.model_id, events=list(self.events),
                      final_answer=answer, start_ts=self.start, end_ts=now_timestamp())
        self.hooks.on_final_answer(trace, None)
        return trace
