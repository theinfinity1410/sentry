"""LangGraph adapter using a graph with separate policy and execution nodes."""
from __future__ import annotations

from typing import Any, Callable, TypedDict
from uuid import uuid4

from sentry.adapters.base import AgentAdapter, FinalAnswer, RuntimeHooks, approved_arguments, safe_event
from sentry.adapters.rawloop import EchoModel
from sentry.core.events import ModelMessage, ToolCall, ToolResult, Trace, canonical_args_hash, now_timestamp


class _State(TypedDict, total=False):
    call: Any
    arguments: Any
    output: Any
    denied: bool
    answer: str


class LangGraphAdapter(AgentAdapter):
    name = "langgraph"
    model_id = "echo-1"

    def __init__(self, *, tools=None, trace_writer=None, echo_model=None, task_text="demo", graph_name="graph"):
        super().__init__()
        self.trace_writer = trace_writer
        self.echo_model = echo_model or EchoModel()
        self.task_text = task_text
        self.graph_name = graph_name
        self.events = []
        for name, fn in (tools or {}).items():
            self.register_tool(name, fn)

    def run(self, task_id: str, *, hooks: RuntimeHooks, trace_writer=None) -> FinalAnswer:
        try:
            from langgraph.graph import END, START, StateGraph
        except ImportError as exc:
            raise ImportError("LangGraphAdapter requires the optional 'langgraph' dependency") from exc
        writer = trace_writer if trace_writer is not None else self.trace_writer
        events = []
        self.events = events
        trace_id, start = uuid4(), now_timestamp()

        def emit(event):
            events.append(event)
            if writer is not None:
                writer.append(event if getattr(writer, "trusted_deterministic_fixture", False) is True else safe_event(event))

        user = ModelMessage(msg_id=uuid4(), trace_id=trace_id, seq=0, role="user", content=self.task_text,
                            model_id=self.model_id, response_id=f"req_{trace_id.hex[:8]}", ts=start)
        emit(user)

        def decide(state: _State) -> dict:
            if not self.tools:
                return {}
            name = next(iter(self.tools))
            args = {"text": self.task_text}
            call = ToolCall(call_id=uuid4(), tool=name, args=args, trace_id=trace_id, seq=len(events),
                            ts=now_timestamp(), parent_msg_id=user.msg_id, args_hash=canonical_args_hash(args))
            emit(call)
            args = approved_arguments(hooks, call, hooks.on_tool_call(call))
            return {"call": call, "arguments": args, "denied": args is None}

        def execute(state: _State) -> dict:
            call = state["call"]
            try:
                output = self.tools[call.tool](**state["arguments"])
                error = None
            except Exception:
                output, error = None, "[omitted]"
            result = ToolResult(call_id=call.call_id, tool=call.tool, result=output, is_error=error is not None,
                                error=error, latency_ms=0.0, trace_id=trace_id, seq=len(events), ts=now_timestamp())
            emit(result)
            hooks.on_tool_result(call, result)
            return {"output": output}

        def finish(state: _State) -> dict:
            if state.get("denied"):
                return {"answer": ""}
            answer = self.echo_model.complete(user_text=self.task_text)
            if "call" in state:
                answer += "::" + str(state.get("output"))
            emit(ModelMessage(msg_id=uuid4(), trace_id=trace_id, seq=len(events), role="assistant", content=answer,
                              model_id=self.model_id, response_id=f"req_{trace_id.hex[:8]}.final", ts=now_timestamp()))
            return {"answer": answer}

        graph = StateGraph(_State)
        graph.add_node("policy", decide)
        graph.add_node("execute", execute)
        graph.add_node("finish", finish)
        graph.add_edge(START, "policy")
        graph.add_conditional_edges("policy", lambda state: "finish" if state.get("denied") or "call" not in state else "execute")
        graph.add_edge("execute", "finish")
        graph.add_edge("finish", END)
        answer = ""
        try:
            state = graph.compile().invoke({})
            answer = state["answer"]
            return FinalAnswer(trace=Trace(trace_id=trace_id, task_id=task_id, model_id=self.model_id,
                                          events=list(events), final_answer=answer, start_ts=start, end_ts=now_timestamp()), text=answer)
        finally:
            trace = Trace(trace_id=trace_id, task_id=task_id, model_id=self.model_id, events=list(events),
                          final_answer=answer, start_ts=start, end_ts=now_timestamp())
            hooks.on_final_answer(trace, None)


__all__ = ["LangGraphAdapter"]
