"""Adapter surface — concrete adapters that realize the RuntimeHooks contract
against a specific framework (Claude Agent SDK, LangGraph, raw tool-loop).

Submodules:
    base        — AgentAdapter ABC + RuntimeHooks Protocol (plan 01.5).
    rawloop     — reference tool-loop implementation, hermetic + deterministic.
                  Used as the test-bed for ``REPLAY-PROOF``.
    langgraph   — optional graph with separate policy and execution nodes.
    claude_sdk  — Claude Agent SDK adapter; driven by an injected SDK client
                  so tests can hermetically script SDK responses.
    noop_hooks  — default RuntimeHooks impl (always-ALLOW). Phase 2's
                  PolicyGate slots in here for real decisions.
"""

from __future__ import annotations

from sentry.adapters.base import AgentAdapter, FinalAnswer, HookDecision, RuntimeHooks
from sentry.adapters.claude_sdk import ClaudeSdkAdapter
from sentry.adapters.langgraph import LangGraphAdapter
from sentry.adapters.claude_sdk_hooks import ClaudeSdkHookBridge
from sentry.adapters.framework_tools import FrameworkToolBridge
from sentry.adapters.noop_hooks import NoOpHooks
from sentry.adapters.rawloop import EchoModel, RawLoopAdapter

__all__ = [
    "AgentAdapter",
    "ClaudeSdkAdapter",
    "ClaudeSdkHookBridge",
    "FrameworkToolBridge",
    "EchoModel",
    "FinalAnswer",
    "HookDecision",
    "LangGraphAdapter",
    "NoOpHooks",
    "RawLoopAdapter",
    "RuntimeHooks",
    "base",
    "claude_sdk",
    "langgraph",
    "noop_hooks",
    "rawloop",
]
#
