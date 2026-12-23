"""Legacy synchronous fake-client adapter.

This protocol is not the Claude Agent SDK and does not intercept provider tools.
Use ``ClaudeSdkHookBridge`` with SDK options for native pre-execution hooks.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, cast
from uuid import uuid4

from sentry.adapters.base import AgentAdapter, FinalAnswer, HookDecision, RuntimeHooks, approved_arguments, safe_event
from sentry.core.events import (
    ModelMessage,
    ToolCall,
    ToolResult,
    Trace,
    Verdict,
    canonical_args_hash,
    now_timestamp,
)
from sentry.core.trace import TraceWriter

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Default Claude model identifier (PRD-v1 Â§ 2.1 F3 â€” cheapest production model).
DEFAULT_MODEL_ID = "claude-haiku-4-5-20251001"


# ---------------------------------------------------------------------------
# ClaudeSdkAdapter
# ---------------------------------------------------------------------------


class ClaudeSdkAdapter(AgentAdapter):
    """Adapter for the legacy synchronous fake-client protocol.

    Args:
        client: Duck-typed SDK client. Must expose
            ``query(prompt, **kw) -> Iterable[Any]``. This is not the native
            Claude Agent SDK client interface.
        tools: Optional dict of pre-registered tools (mirrors rawloop API).
        trace_writer: Optional :class:`TraceWriter` for persistence; when
            ``None`` events accumulate in-memory (used by parity tests).
        task_text: User-side task text. Passed into the SDK as the prompt
            argument; the SDK is responsible for any framing.
        model_id: Identifier of the Claude model being driven. Default
            :data:`DEFAULT_MODEL_ID` (``claude-haiku-4-5-20251001``).
        max_messages: Safety cap on the number of SDK messages consumed
            per run. Defaults to ``16``; protects against runaway agents
            in long-running test environments.

    Event sequence (parity with :class:`RawLoopAdapter`):

        1. ``ModelMessage`` (role=user) carrying ``task_text``.
        2. ``ToolCall`` for the first ``tool_use`` message emitted by the SDK.
        3. ``ToolResult`` carrying the tool's output (or error).
        4. ``ModelMessage`` (role=assistant) carrying the SDK's final text.
        5. ``hooks.on_final_answer`` once. Return :class:`FinalAnswer`.

    On policy DENY: only events 1-2 are emitted; on_final_answer is still
    invoked once with an empty final answer (matches rawloop's short-
    circuit contract).
    """

    name = "claude-sdk"
    model_id = DEFAULT_MODEL_ID

    def __init__(
        self,
        *,
        client: Any,
        tools: dict[str, Callable[..., Any]] | None = None,
        trace_writer: TraceWriter | None = None,
        task_text: str = "demo",
        model_id: str = DEFAULT_MODEL_ID,
        max_messages: int = 16,
    ) -> None:
        super().__init__()
        self.client = client
        self.trace_writer = trace_writer
        self.task_text = task_text
        self.model_id = model_id
        self.max_messages = max_messages
        self.events: list[ModelMessage | ToolCall | ToolResult | Verdict] = []
        if tools:
            for name_, fn in tools.items():
                self.register_tool(name_, fn)

    # ----- internals -----

    def _write_event(self, event: ModelMessage | ToolCall | ToolResult | Verdict) -> None:
        """Append to in-memory list and persist if a writer is configured."""
        self.events.append(event)
        writer = getattr(self, "_run_writer", self.trace_writer)
        if writer is not None:
            writer.append(event if getattr(writer, "trusted_deterministic_fixture", False) is True else safe_event(event))

    @staticmethod
    def _iter_sdk_messages(client: Any, prompt: str, **kw: Any) -> Iterable[Any]:
        """Wrap ``client.query`` to tolerate either a list or an iterator."""
        result = client.query(prompt, **kw)
        # ``result`` is expected to be an iterator (duck-typed). Tests pass
        # either an ``iter([...])`` (already an iterator) or a list. Make
        # sure we always return an iterable that can be exhausted once.
        if isinstance(result, list):
            return iter(result)
        # ``result`` is itself iterable; cast through Iterable[Any] for the
        # type-checker without runtime conversion.
        return cast(Iterable[Any], result)

    def _emit_user_message(self, trace_id: Any) -> ModelMessage:
        """Step 1: emit the user-side ModelMessage."""
        msg = ModelMessage(
            msg_id=uuid4(),
            trace_id=trace_id,
            seq=0,
            role="user",
            content=self.task_text,
            model_id=self.model_id,
            response_id=f"req_{trace_id.hex[:8]}",
            ts=now_timestamp(),
        )
        self._write_event(msg)
        return msg

    def _emit_final_message(
        self,
        trace_id: Any,
        seq: int,
        content: str,
    ) -> ModelMessage:
        """Emit the final assistant ModelMessage carrying the SDK's terminal text."""
        msg = ModelMessage(
            msg_id=uuid4(),
            trace_id=trace_id,
            seq=seq,
            role="assistant",
            content=content,
            model_id=self.model_id,
            response_id=f"req_{trace_id.hex[:8]}.final",
            ts=now_timestamp(),
        )
        self._write_event(msg)
        return msg

    def _resolve_final_text(self, tool_output: Any, tool_name: str | None) -> str:
        """Build the assistant's final answer text from the tool output.

        Mirrors rawloop's contract: the final assistant message contains the
        tool output verbatim (when a tool was called) or just the prompt
        echo when no tool was invoked. We do NOT double-encode strings the
        tool already serialized (e.g. ``JsonEchoTool`` returns JSON text).
        """
        if tool_output is None:
            return f"<echo:{self.task_text}>"
        if tool_name is None:
            return f"<echo:{self.task_text}>"
        if isinstance(tool_output, str):
            return f"<echo:{self.task_text}>::{tool_output}"
        return f"<echo:{self.task_text}>::{tool_output!s}"

    # ----- main entry point -----

    def run(
        self,
        task_id: str,
        *,
        hooks: RuntimeHooks,
        trace_writer: TraceWriter | None = None,
    ) -> FinalAnswer:
        """Drive the Claude Agent SDK loop until a terminal text message.

        Sequence:
          1. Emit user ``ModelMessage``.
          2. ``client.query(prompt, tools=list(self.tools))`` and iterate.
          3. On first ``tool_use`` message: build ``ToolCall``, gate it
             through ``hooks.on_tool_call``. If DENY, short-circuit.
          4. Invoke the registered tool. Emit ``ToolResult``.
          5. Capture the next ``text`` message as the final answer.
          6. Emit final ``ModelMessage`` + invoke ``hooks.on_final_answer``.
        """
        self._run_writer = trace_writer if trace_writer is not None else self.trace_writer
        ts_start = now_timestamp()
        trace_id = uuid4()
        seq = 0

        # ----- 1. user ModelMessage -----
        user_msg = self._emit_user_message(trace_id)
        seq += 1

        # ----- 2. SDK turn -----
        tool_name_used: str | None = None
        tool_output: Any = None
        final_text: str = f"<echo:{self.task_text}>"

        # Pass tool names to the SDK via the ``tools`` kwarg. The SDK is
        # responsible for any prompt-framing (system prompt, etc.). Tests
        # assert this kwarg appears in ``client.calls``.
        sdk_kwargs: dict[str, Any] = {}
        if self.tools:
            sdk_kwargs["tools"] = list(self.tools.keys())

        messages = self._iter_sdk_messages(self.client, self.task_text, **sdk_kwargs)
        sdk_message_count = 0

        for message in messages:
            sdk_message_count += 1
            if sdk_message_count > self.max_messages:
                # Safety: stop consuming runaway SDK streams.
                break

            kind = getattr(message, "kind", None)

            if kind == "tool_use":
                # Resolve the tool name + args from the SDK message.
                tool_name = getattr(message, "name", None)
                if tool_name is None or tool_name not in self.tools:
                    # Unknown tool â€” skip (no registered handler). Equivalent
                    # to rawloop's no-tools path.
                    continue

                tool_args = dict(getattr(message, "input", {}) or {})
                call_id = uuid4()
                call = ToolCall(
                    call_id=call_id,
                    tool=tool_name,
                    args=tool_args,
                    trace_id=trace_id,
                    seq=seq,
                    ts=now_timestamp(),
                    parent_msg_id=user_msg.msg_id,
                    args_hash=canonical_args_hash(tool_args),
                )
                self._write_event(call)
                seq += 1

                # ----- 3. pre-tool hook -----
                decision: HookDecision = hooks.on_tool_call(call)
                effective_args = approved_arguments(hooks, call, decision)
                if effective_args is None:
                    # Short-circuit: emit final answer with empty text,
                    # then return. Same contract as rawloop.
                    trace = Trace(
                        trace_id=trace_id,
                        task_id=task_id,
                        model_id=self.model_id,
                        events=list(self.events),
                        final_answer="",
                        start_ts=ts_start,
                        end_ts=now_timestamp(),
                    )
                    hooks.on_final_answer(trace, None)
                    return FinalAnswer(trace=trace, text="")

                # ----- 4. invoke tool -----
                try:
                    tool_output = self.tools[tool_name](**effective_args)
                    is_error = False
                    error_msg: str | None = None
                except Exception as exc:
                    tool_output = None
                    is_error = True
                    error_msg = "[omitted]"

                result = ToolResult(
                    call_id=call.call_id,
                    tool=tool_name,
                    result=tool_output,
                    is_error=is_error,
                    error=error_msg,
                    latency_ms=0.0,
                    trace_id=trace_id,
                    seq=seq,
                    ts=now_timestamp(),
                )
                self._write_event(result)
                seq += 1

                # Post-tool hook.
                hooks.on_tool_result(call, result)

                # Don't break â€” keep consuming messages so we can find the
                # terminal ``text`` message (matches how real Claude SDK
                # streams tool_use then text in one turn).
                continue

            if kind == "text":
                text_value = getattr(message, "text", "") or ""
                # SDK text is the source of truth for the final answer.
                # When a tool was called, the SDK typically composes the
                # answer itself (echo + tool output). When no tool was
                # called, the SDK text is the terminal response.
                final_text = text_value
                # First text message ends the SDK turn â€” stop iterating.
                break

            # Unknown kind: skip (forward-compat).
            continue

        # ----- 5. final assistant ModelMessage -----
        # Default: if SDK produced no text and no tool was called, fall
        # back to the echo for hermetic parity with rawloop. When a tool
        # was called, the SDK is expected to have provided text.
        if not final_text and tool_name_used is None:
            final_text = f"<echo:{self.task_text}>"

        final_msg = self._emit_final_message(trace_id, seq, final_text)
        trace = Trace(
            trace_id=trace_id,
            task_id=task_id,
            model_id=self.model_id,
            events=list(self.events),
            final_answer=final_text,
            start_ts=ts_start,
            end_ts=final_msg.ts,
        )
        # ----- 6. final-answer hook -----
        hooks.on_final_answer(trace, None)
        return FinalAnswer(trace=trace, text=final_text)


__all__ = ["DEFAULT_MODEL_ID", "ClaudeSdkAdapter"]
#
