"""Shared interfaces for the opt-in runtime. No plugin discovery or I/O."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from uuid import UUID


@dataclass(frozen=True)
class RunContext:
    trace_id: UUID
    root_id: UUID
    profile: str
    session_id: str
    task_id: str
    policy_revision: str
    parent_id: UUID | None = None


@dataclass(frozen=True)
class Tool:
    id: str
    schema: Mapping[str, Any]
    invoke: Callable[..., Any]  # Called with validated keyword arguments.
    effect: Literal["read", "write"] = "read"
    authorize: Callable[[dict[str, Any]], bool] | None = None
    max_cost: float | None = None


@dataclass(frozen=True)
class Result:
    call_id: UUID
    status: Literal["ok", "denied", "invalid", "timeout", "cancelled", "error", "unknown"]
    reason: str
    content: Any = None
    retryable: bool = False


class Repository(Protocol):
    def list(self, path: str = ".") -> dict[str, Any]: ...
    def read(self, path: str) -> dict[str, Any]: ...
    def search(self, query: str, path: str = ".") -> dict[str, Any]: ...


class Journal(Protocol):
    def start_run(self, context: RunContext) -> None: ...
    def finish_run(self, trace_id: UUID, status: str) -> None: ...
    def record_decision(self, trace_id: UUID, call_id: UUID, tool: str,
                        allowed: bool, reason: str) -> None: ...
    def finish_call(self, trace_id: UUID, call_id: UUID, status: str, reason: str) -> None: ...
