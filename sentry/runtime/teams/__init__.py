"""Bounded delegation using the runtime dispatcher and journal.

All envelopes and authority must be constructed by trusted application code.
"""
from __future__ import annotations

import asyncio
import copy
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from types import MappingProxyType, SimpleNamespace
from typing import Any, Awaitable, Callable, Literal
from uuid import uuid4

from sentry.core.budget import RuntimeBudget
from sentry.runtime.contracts import RunContext
from sentry.runtime.dispatcher import Dispatcher


@dataclass(frozen=True)
class Authority:
    allow: frozenset[str]
    read_paths: tuple[tuple[str, tuple[str, ...]], ...]
    max_calls: int
    tool_limits: tuple[tuple[str, int], ...] = ()
    max_cost: float | None = None

    def __post_init__(self):
        # Reject mutable inputs: frozen dataclasses alone do not freeze their contents.
        if (not isinstance(self.allow, frozenset) or not all(isinstance(x, str) and x for x in self.allow)
                or not isinstance(self.read_paths, tuple) or not isinstance(self.tool_limits, tuple)):
            raise TypeError('authority requires immutable collections')
        for entry in self.read_paths:
            if (not isinstance(entry, tuple) or len(entry) != 2 or not isinstance(entry[0], str)
                    or not isinstance(entry[1], tuple) or not all(isinstance(x, str) for x in entry[1])):
                raise TypeError('invalid immutable paths')
        for entry in self.tool_limits:
            if (not isinstance(entry, tuple) or len(entry) != 2 or not isinstance(entry[0], str)
                    or type(entry[1]) is not int or entry[1] < 0):
                raise ValueError('invalid tool limit')
        if (len(dict(self.read_paths)) != len(self.read_paths) or len(dict(self.tool_limits)) != len(self.tool_limits)
                or type(self.max_calls) is not int or self.max_calls < 0
                or (self.max_cost is not None and (not isinstance(self.max_cost, (int, float))
                    or not math.isfinite(self.max_cost) or self.max_cost < 0))):
            raise ValueError('invalid authority')

    @classmethod
    def from_profile(cls, profile):
        return cls(frozenset(profile.allow), tuple(sorted((k, tuple(v)) for k, v in profile.read_paths.items())),
                   profile.max_calls, tuple(sorted(profile.tool_limits.items())), profile.max_cost)

    def profile(self):
        return SimpleNamespace(allow=self.allow, read_paths=dict(self.read_paths), max_calls=self.max_calls,
                               tool_limits=dict(self.tool_limits), max_cost=self.max_cost)


@dataclass(frozen=True)
class DelegationEnvelope:
    owner_id: str
    task_id: str
    dependencies: tuple[str, ...]
    authority: Authority
    deadline: datetime | None = None

    def __post_init__(self):
        if (not isinstance(self.owner_id, str) or not self.owner_id.strip() or not isinstance(self.task_id, str)
                or not self.task_id.strip() or not isinstance(self.dependencies, tuple)
                or not all(isinstance(d, str) and d for d in self.dependencies)
                or not isinstance(self.authority, Authority)):
            raise ValueError('owner and task IDs must be nonempty')
        if self.deadline is not None and (self.deadline.tzinfo is None or self.deadline.utcoffset() is None):
            raise ValueError('deadline must be timezone-aware')
        if self.authority.max_calls < 0:
            raise ValueError('invalid budget')


@dataclass(frozen=True)
class Task:
    envelope: DelegationEnvelope
    run: Callable[[Callable[..., Awaitable], MappingProxyType], Awaitable[Any]]
    result_type: type = object

    def __post_init__(self):
        if not isinstance(self.result_type, type) or not callable(self.run):
            raise TypeError("expected a handler and a result type")


@dataclass(frozen=True)
class Outcome:
    status: Literal['completed', 'failed', 'skipped', 'cancelled']
    value: Any = None


class Team:
    """A trusted root and its task graph. Call close after all work ends."""
    def __init__(self, context: RunContext, owner_id: str, authority: Authority, tools, journal,
                 *, deadline: datetime | None = None, max_depth: int = 8,
                 max_tasks: int = 128, _ancestors=(), _path=(), _anchor=None, _remaining=None):
        if (not isinstance(owner_id, str) or not owner_id.strip()
                or type(max_depth) is not int or max_depth < 1
                or type(max_tasks) is not int or max_tasks < 1):
            raise ValueError('invalid owner or depth')
        self._remaining = [max_tasks] if _remaining is None else _remaining
        self.context, self.owner_id, self.authority = context, owner_id, authority
        self.tools, self.journal, self.deadline, self.max_depth = tuple(tools), journal, deadline, max_depth
        if deadline is not None and (deadline.tzinfo is None or deadline.utcoffset() is None):
            raise ValueError('deadline must be timezone-aware')
        self._ancestors, self._path = _ancestors, _path
        self._anchor = _anchor or RuntimeBudget(context.root_id, context.trace_id)
        self._owns_anchor = _anchor is None
        self._closed = False
        self._running = False

    def close(self):
        if self._running:
            raise RuntimeError('team is running')
        if not self._closed:
            self._closed = True
            if self._owns_anchor:
                self._anchor.close()

    async def run(self, tasks: tuple[Task, ...], *, concurrency: int = 1,
                  mode: Literal['fail_fast', 'collect'] = 'collect') -> dict[str, Outcome]:
        if (self._closed or self._running or type(concurrency) is not int
                or concurrency < 1 or mode not in ('fail_fast', 'collect')):
            raise ValueError('invalid team state or scheduling options')
        if len(tasks) > self._remaining[0]:
            raise ValueError("team task limit exceeded")
        by_id = {t.envelope.task_id: t for t in tasks}
        if len(by_id) != len(tasks):
            raise ValueError('duplicate task ID')
        for task in tasks:
            e = task.envelope
            if (e.owner_id != self.owner_id or e.task_id in self._path or len(self._path) >= self.max_depth
                    or len(set(e.dependencies)) != len(e.dependencies) or any(d not in by_id for d in e.dependencies)):
                raise ValueError('invalid owner or dependencies')
        visited, visiting = set(), set()
        def visit(name, depth):
            if name in visiting:
                raise ValueError('dependency cycle')
            if name in visited:
                return
            visiting.add(name)
            for dep in by_id[name].envelope.dependencies:
                visit(dep, depth + 1)
            visiting.remove(name)
            visited.add(name)
        for name in by_id:
            visit(name, 1)
        # No await between checking and reserving. All descendants and retries
        # share the root's task allowance, including tasks without tool calls.
        self._remaining[0] -= len(tasks)
        results, active = {}, {}
        aborted = False

        async def execute(task):
            e = task.envelope
            context = RunContext(uuid4(), self.context.root_id, self.context.profile, self.context.session_id,
                                 e.task_id, self.context.policy_revision, self.context.trace_id)
            deadline = min((d for d in (self.deadline, e.deadline) if d is not None), default=None)
            lineage = (*self._ancestors, (self.context.trace_id, self.authority))
            ancestors = tuple((trace, auth.max_calls, dict(auth.tool_limits), auth.max_cost)
                              for trace, auth in lineage)
            dispatcher = Dispatcher(context, e.authority.profile(), self.tools, self.journal,
                                    ancestors=ancestors,
                                    ancestor_profiles=tuple(auth.profile() for _, auth in lineage))
            pending = set()
            children = set()
            closed = False
            async def invoke(tool_id, args):
                if closed or asyncio.current_task().cancelling():
                    raise RuntimeError('task ended')
                if deadline is not None and datetime.now(timezone.utc) >= deadline:
                    raise TimeoutError('task deadline expired')
                call = asyncio.create_task(dispatcher.invoke(tool_id, args))
                pending.add(call)
                try:
                    result = await call
                    if asyncio.current_task().cancelling():
                        raise asyncio.CancelledError
                    return result
                finally:
                    pending.discard(call)
            async def delegate(tasks, *, concurrency=1, mode='collect'):
                if closed or asyncio.current_task().cancelling():
                    raise RuntimeError('task ended')
                if deadline is not None and datetime.now(timezone.utc) >= deadline:
                    raise TimeoutError('task deadline expired')
                child = Team(context, self.owner_id, e.authority, self.tools, self.journal,
                             deadline=deadline, max_depth=self.max_depth, _ancestors=lineage,
                             _path=(*self._path, e.task_id), _anchor=self._anchor,
                             _remaining=self._remaining)
                future = asyncio.create_task(child.run(tasks, concurrency=concurrency, mode=mode))
                children.add(future)
                try:
                    return await future
                finally:
                    children.discard(future)
                    child.close()
            # The callable remains compatible with registered agents; delegation is an
            # explicit trusted capability, not parsed from task text.
            invoke.delegate = delegate
            started = False
            status = 'failed'
            try:
                self.journal.start_run(context)
                started = True
                remaining = None if deadline is None else (deadline - datetime.now(timezone.utc)).total_seconds()
                if remaining is not None and remaining <= 0:
                    return Outcome('failed')
                inputs = MappingProxyType({d: copy.deepcopy(results[d].value) for d in e.dependencies})
                value = await asyncio.wait_for(task.run(invoke, inputs), timeout=remaining)
                if not isinstance(value, task.result_type):
                    return Outcome('failed')
                status = 'completed'
                return Outcome(status, value)
            except asyncio.CancelledError:
                status = 'cancelled'
                raise
            except Exception:
                return Outcome('failed')
            finally:
                closed = True
                for call in (*pending, *children):
                    call.cancel()
                if pending or children:
                    await asyncio.gather(*pending, *children, return_exceptions=True)
                dispatcher.close()
                if started:
                    self.journal.finish_run(context.trace_id, status)

        self._running = True
        try:
            while len(results) < len(tasks):
                for name, task in by_id.items():
                    if name in results or name in active:
                        continue
                    deps = task.envelope.dependencies
                    if all(d in results for d in deps):
                        if aborted or any(results[d].status != 'completed' for d in deps):
                            results[name] = Outcome('skipped')
                        elif len(active) < concurrency:
                            active[name] = asyncio.create_task(execute(task))
                if not active:
                    continue
                done, _ = await asyncio.wait(active.values(), return_when=asyncio.FIRST_COMPLETED)
                for name, future in list(active.items()):
                    if future in done:
                        results[name] = future.result()
                        del active[name]
                        if results[name].status == 'failed' and mode == 'fail_fast':
                            aborted = True
                if aborted:
                    for future in active.values():
                        future.cancel()
                    if active:
                        await asyncio.gather(*active.values(), return_exceptions=True)
                        results.update({name: Outcome('cancelled') for name in active})
                        active.clear()
            return results
        except asyncio.CancelledError:
            for future in active.values():
                future.cancel()
            await asyncio.gather(*active.values(), return_exceptions=True)
            raise
        finally:
            for future in active.values():
                future.cancel()
            if active:
                await asyncio.gather(*active.values(), return_exceptions=True)
            self._running = False
