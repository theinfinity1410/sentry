"""Cross-feature checks run once the repository PR has its prerequisites."""
import asyncio
from dataclasses import replace
from importlib.util import find_spec

import pytest

if find_spec("sentry.runtime.dispatcher") is None:
    pytest.skip("Requires the Phase 1 dispatcher stack", allow_module_level=True)

from examples.phase1 import CONFIG, demo
from sentry.connectors.registry import RepositoryRegistry
from sentry.core.trace import TraceReader, TraceWriter
from sentry.runtime.application import Runtime
from sentry.runtime.registry import AgentRegistry


def test_two_profiles_share_session_without_sharing_access(tmp_path, monkeypatch):
    original = RepositoryRegistry.tools
    accessed = []

    def track(registry, config, profile):
        for tool in original(registry, config, profile):
            def spy(*, _tool=tool, **kwargs):
                accessed.append((_tool.id, kwargs.get("path")))
                return _tool.invoke(**kwargs)

            yield replace(tool, invoke=spy)

    monkeypatch.setattr(RepositoryRegistry, "tools", track)
    asyncio.run(demo(tmp_path))
    assert sorted(accessed) == [
        ("repo.app.read", "notes/today.txt"),
        ("repo.app.search", "src"),
        ("repo.handbook.read", "hours.txt"),
    ]
    with TraceReader(tmp_path / "runs.duckdb") as reader:
        runs = reader.list_runs()
        assert len(runs) == 2
        assert {run["profile"] for run in runs} == {"developer", "assistant"}
        assert {run["session_id"] for run in runs} == {"demo"}
        assert len({run["root_id"] for run in runs}) == 2
        assert all(run["status"] == "completed" for run in runs)
        calls = [reader.list_calls(run["trace_id"]) for run in runs]
        assert sorted(map(len, calls)) == [1, 4]
        for secret in ("Ship on Friday", "launch", "09:00 to 17:00"):
            assert secret not in repr((runs, calls))


@pytest.mark.parametrize("cancel", [False, True])
def test_abnormal_exit_revokes_agent_access(tmp_path, cancel):
    path = tmp_path / "config.yaml"
    path.write_text(CONFIG, encoding="utf-8")
    agents = AgentRegistry()
    saved = []

    async def abort(invoke, task):
        saved.append(invoke)
        if cancel:
            raise asyncio.CancelledError
        raise ValueError("agent stopped")

    agents.register("abort", lambda: abort)
    db = tmp_path / "runs.duckdb"
    with TraceWriter(db) as journal:
        runtime = Runtime(path, agents, RepositoryRegistry(), journal)
        with pytest.raises(asyncio.CancelledError if cancel else ValueError):
            asyncio.run(runtime.run("abort", "developer", "private", session_id="demo"))
        with pytest.raises(RuntimeError, match="ended"):
            asyncio.run(saved[0]("repo.app.read", {"path": "src/app.py"}))
    with TraceReader(db) as reader:
        run, = reader.list_runs()
        assert run["status"] == ("cancelled" if cancel else "failed")
        assert reader.list_calls(run["trace_id"]) == []
