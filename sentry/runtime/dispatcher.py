"""Fail-closed async dispatcher for the opt-in runtime."""
from __future__ import annotations

import asyncio
import copy
import fnmatch
import inspect
import json
import re
from pathlib import PurePosixPath
from uuid import uuid4

import jsonschema

from sentry.core.budget import RuntimeBudget
from sentry.runtime.contracts import Result


class Dispatcher:
    def __init__(self, context, profile, tools, journal, *, timeout=10.0, ancestors=(), ancestor_profiles=()):
        self.context, self.profile, self.journal, self.timeout = context, profile, journal, timeout
        self._tools = {}
        self._grants = copy.deepcopy(profile)
        self._ancestor_profiles = copy.deepcopy(tuple(ancestor_profiles))
        for tool in tools:
            if not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+", tool.id) or tool.id in self._tools:
                raise ValueError("invalid or duplicate tool ID")
            schema = copy.deepcopy(dict(tool.schema))
            jsonschema.validators.validator_for(schema).check_schema(schema)
            self._tools[tool.id] = (tool, schema)
        self._budget = RuntimeBudget(context.root_id, context.trace_id, ancestors)
        self._closed = False

    def close(self):
        if not self._closed:
            self._closed = True
            self._budget.close()

    async def invoke(self, tool_id, arguments):
        if self._closed:
            raise RuntimeError("dispatcher is closed")
        call_id = uuid4()
        # Unknown identifiers may contain untrusted text and are never persisted.
        known = isinstance(tool_id, str) and tool_id in self._tools
        journal_tool = tool_id if known else "[unknown]"
        status, reason = "denied", "unknown_tool"
        args = None
        tool = None
        if known:
            tool, schema = self._tools[tool_id]
            if tool_id not in self._grants.allow or any(tool_id not in p.allow for p in self._ancestor_profiles):
                reason = "not_allowed"
            elif tool.effect != "read":
                reason = "write_forbidden"
            else:
                try:
                    args = copy.deepcopy(arguments)
                    if not isinstance(args, dict):
                        raise ValueError()
                    jsonschema.validate(args, schema)
                    if not all(self._scope(tool_id, args, p) for p in (self._grants, *self._ancestor_profiles)):
                        reason = "scope_denied"
                    elif tool.authorize is not None and tool.authorize(copy.deepcopy(args)) is not True:
                        reason = "authorization_denied"
                    else:
                        reason = self._budget.reserve(tool_id, self._grants.max_calls,
                            getattr(self._grants, "tool_limits", {}).get(tool_id),
                            getattr(self._grants, "max_cost", None), tool.max_cost)
                        if reason is None:
                            status, reason = "ok", "allowed"
                except jsonschema.ValidationError:
                    status, reason = "invalid", "invalid_arguments"
                except Exception:
                    status, reason = "denied", "validation_failed"
        if status != "ok" and reason not in ("call_limit", "tool_limit", "unknown_cost", "cost_limit"):
            self._budget.deny()
        # A decision write is a prerequisite for invocation. Never expose its error.
        try:
            self.journal.record_decision(self.context.trace_id, call_id, journal_tool, status == "ok", reason)
        except Exception:
            if status == "ok":
                self._budget.release_unstarted(tool_id, tool.max_cost)
            return Result(call_id, "error", "storage_failure")
        content = None
        if status == "ok":
            try:
                async def execute():
                    if inspect.iscoroutinefunction(tool.invoke):
                        return await tool.invoke(**args)
                    value = await asyncio.to_thread(tool.invoke, **args)
                    if inspect.isawaitable(value):
                        return await value
                    return value
                content = await asyncio.wait_for(execute(), timeout=self.timeout)
                # Limit transport payloads and reject non-JSON values.
                encoded = json.dumps(content, ensure_ascii=True, allow_nan=False)
                if len(encoded.encode("utf-8")) > 65536:
                    content = {"omitted": True, "truncated": True}
                status, reason = "ok", "completed"
            except asyncio.TimeoutError:
                status, reason = "timeout", "timeout"
            except asyncio.CancelledError:
                status, reason = "cancelled", "cancelled"
            except Exception:
                content = None
                status, reason = "error", "tool_error"
        try:
            self.journal.finish_call(self.context.trace_id, call_id, status, reason)
        except Exception:
            return Result(call_id, "error", "storage_failure")
        return Result(call_id, status, reason, content, retryable=status == "timeout")

    def _scope(self, tool_id, args, grants=None):
        parts = tool_id.split(".")
        if len(parts) < 3 or parts[0] != "repo":
            return True
        paths = getattr(grants or self._grants, "read_paths", {}).get(parts[1])
        path = args.get("path", ".")
        if not isinstance(path, str) or "\\" in path or path.startswith("/") or re.match(r"^[A-Za-z]:", path):
            return False
        p = PurePosixPath(path)
        if ".." in p.parts:
            return False
        if paths is None:
            return True
        if self._ancestor_profiles:
            from sentry.connectors._common import matches

            # The repository itself is bound to the root profile. A narrower
            # descendant must cover the entire subtree before enumeration.
            if parts[-1] in {"list", "search"}:
                return any(pattern == "**" or (
                    pattern.endswith("/**") and
                    (matches(str(p), pattern[:-3]) or matches(str(p), pattern))
                ) for pattern in paths)
            return any(matches(str(p), pattern) for pattern in paths)
        return any(fnmatch.fnmatchcase(str(p), pattern) for pattern in paths)
