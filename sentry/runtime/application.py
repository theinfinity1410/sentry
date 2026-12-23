"""Run a trusted agent with a fresh, profile-bound tool catalog."""
from __future__ import annotations

import asyncio
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

from sentry.connectors.registry import RepositoryRegistry
from sentry.runtime.config import load_config
from sentry.runtime.contracts import Journal, Result, RunContext
from sentry.runtime.dispatcher import Dispatcher
from sentry.runtime.registry import AgentRegistry


class Runtime:
    """The caller owns the journal. Never derive launch parameters from agent input."""

    def __init__(self, path: Path, agents: AgentRegistry, repositories: RepositoryRegistry,
                 journal: Journal):
        self._config = load_config(path)
        self._revision = sha256(self._config.model_dump_json().encode()).hexdigest()
        self._agents = agents
        self._repositories = repositories
        self._journal = journal

    async def run_team(self, profile: str, owner_id: str, tasks, *, session_id: str,
                       concurrency: int = 1, mode: str = "collect", deadline=None,
                       max_depth: int = 8, max_tasks: int = 128):
        """Run trusted delegation tasks under one profile and root trace.

        Callers supply owner identity and task definitions from trusted application
        context. Task text and tool results are never used to establish authority.
        """
        from sentry.runtime.teams import Authority, Team

        grants = self._config.profiles[profile]
        trace_id = uuid4()
        context = RunContext(trace_id, trace_id, profile, session_id, str(uuid4()), self._revision)
        tools = self._repositories.tools(self._config, grants)
        team = Team(context, owner_id, Authority.from_profile(grants), tools, self._journal,
                    deadline=deadline, max_depth=max_depth, max_tasks=max_tasks)
        started = False
        status = "failed"
        try:
            self._journal.start_run(context)
            started = True
            results = await team.run(tuple(tasks), concurrency=concurrency, mode=mode)
            status = "completed" if all(result.status == "completed" for result in results.values()) else "failed"
            return results
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        finally:
            team.close()
            if started:
                self._journal.finish_run(trace_id, status)

    async def run(self, agent: str, profile: str, task: str, *, session_id: str) -> Any:
        """Start an independent root. Task text is only passed to the agent."""
        grants = self._config.profiles[profile]
        trace_id = uuid4()
        context = RunContext(trace_id, trace_id, profile, session_id,
                             str(uuid4()), self._revision)
        dispatcher = None
        pending: set[asyncio.Task] = set()
        closed = False

        async def invoke(tool_id: str, arguments: dict[str, Any]) -> Result:
            nonlocal dispatcher
            if closed:
                raise RuntimeError("Run has ended")
            # Resolve plugins only once a registered agent requests a tool.
            if dispatcher is None:
                tools = self._repositories.tools(self._config, grants)
                dispatcher = Dispatcher(context, grants, tools, self._journal)
            call = asyncio.create_task(dispatcher.invoke(tool_id, arguments))
            pending.add(call)
            try:
                result = await call
                if asyncio.current_task().cancelling():
                    raise asyncio.CancelledError
                return result
            finally:
                pending.discard(call)

        self._journal.start_run(context)
        status = "failed"
        try:
            result = await self._agents.run(agent, invoke, task)
            status = "completed"
            return result
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        finally:
            closed = True
            try:
                for call in pending:
                    call.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
            finally:
                try:
                    if dispatcher is not None:
                        dispatcher.close()
                finally:
                    self._journal.finish_run(trace_id, status)
